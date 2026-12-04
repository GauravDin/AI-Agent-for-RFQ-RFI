[CmdletBinding()]
param([switch]$NoBrowser, [switch]$ShowApiToken)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$runtime = Join-Path $root '.runtime'
$logs = Join-Path $runtime 'logs'
$stateFile = Join-Path $runtime 'services.json'
$tokenFile = Join-Path $runtime 'api-token.dpapi'
$session = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$startupLog = Join-Path $logs 'startup.log'
$backendUrl = 'http://127.0.0.1:8000'
$frontendUrl = 'http://127.0.0.1:5173'
$created = [System.Collections.Generic.List[System.Diagnostics.Process]]::new()

function Write-Status([string]$Text) {
    Add-Content -LiteralPath $startupLog -Value "[$(Get-Date -Format o)] $Text" -Encoding UTF8
    Write-Host $Text
}

function Get-Fingerprint([string]$Text) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try { [BitConverter]::ToString($algorithm.ComputeHash([Text.Encoding]::UTF8.GetBytes($Text))).Replace('-', '') }
    finally { $algorithm.Dispose() }
}

function Get-ContentHash([string]$Path) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try { [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '') }
    finally { $stream.Dispose(); $algorithm.Dispose() }
}

function Save-Text([string]$Path, [string]$Value) {
    $temporary = "$Path.$PID.tmp"
    [IO.File]::WriteAllText($temporary, $Value)
    if ([IO.File]::Exists($Path)) { [IO.File]::Replace($temporary, $Path, [NullString]::Value) }
    else { [IO.File]::Move($temporary, $Path) }
}

function Get-ApiToken {
    if ($env:RFP_API_TOKEN) {
        if ($env:RFP_API_TOKEN -notmatch '^[!-~]+$') { throw 'RFP_API_TOKEN must contain printable ASCII characters without spaces.' }
        return $env:RFP_API_TOKEN
    }
    Add-Type -AssemblyName System.Security
    $scope = [Security.Cryptography.DataProtectionScope]::CurrentUser
    if (-not (Test-Path -LiteralPath $tokenFile -PathType Leaf)) {
        $random = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $buffer = [byte[]]::new(32); $random.GetBytes($buffer) }
        finally { $random.Dispose() }
        $newToken = [Convert]::ToBase64String($buffer).TrimEnd('=').Replace('+', '-').Replace('/', '_')
        $encrypted = [Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($newToken), $null, $scope)
        Save-Text $tokenFile ([Convert]::ToBase64String($encrypted))
    }
    try {
        $encrypted = [Convert]::FromBase64String([IO.File]::ReadAllText($tokenFile))
        return [Text.Encoding]::UTF8.GetString([Security.Cryptography.ProtectedData]::Unprotect($encrypted, $null, $scope))
    } catch { throw 'The saved API token could not be decrypted. Run under the Windows account that created it or supply RFP_API_TOKEN.' }
}

function Get-Program([string]$Name, [string[]]$KnownPaths = @()) {
    $found = Get-Command $Name -CommandType Application -All -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
    foreach ($path in (@($found) + $KnownPaths)) {
        if ($path -and (Test-Path -LiteralPath $path -PathType Leaf)) { return $path }
    }
    return $null
}

function Update-Path {
    $paths = @($env:Path, [Environment]::GetEnvironmentVariable('Path', 'Machine'), [Environment]::GetEnvironmentVariable('Path', 'User')) -join ';'
    $env:Path = (($paths -split ';') | Where-Object { $_ } | Select-Object -Unique) -join ';'
}

function Start-Logged([string]$Exe, [string[]]$Arguments, [string]$Dir, [string]$Name, [switch]$Wait) {
    $output = Join-Path $logs "$session-$Name.log"
    $errors = Join-Path $logs "$session-$Name-error.log"
    $process = Start-Process -FilePath $Exe -ArgumentList $Arguments -WorkingDirectory $Dir -WindowStyle Hidden -PassThru -Wait:$Wait -RedirectStandardOutput $output -RedirectStandardError $errors
    return $process
}

function Invoke-Logged([string]$Exe, [string[]]$Arguments, [string]$Dir, [string]$Name) {
    $process = Start-Logged $Exe $Arguments $Dir $Name -Wait
    if ($process.ExitCode -ne 0) { throw "$Name failed (exit $($process.ExitCode)). See $session-$Name logs in $logs." }
}

function Install-Package([string]$Id, [string]$Label) {
    $winget = Get-Program 'winget.exe' @("$env:LOCALAPPDATA\Microsoft\WindowsApps\winget.exe")
    if (-not $winget) { throw "$Label is missing and Windows Package Manager is unavailable. Install or update Microsoft App Installer, then run start.bat again." }
    Write-Status "Installing $Label through Windows Package Manager. Approve the installer if Windows prompts."
    try {
        Invoke-Logged $winget @('install', '--id', $Id, '--exact', '--source', 'winget', '--silent', '--disable-interactivity', '--accept-package-agreements', '--accept-source-agreements') $root "install-$Id"
    } catch { throw "$_ Install $Label manually if the package manager cannot complete the installation, then run start.bat again." }
    Update-Path
}

function Find-Python {
    $candidates = @(Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
    foreach ($version in @('312', '313', '311', '314')) {
        $candidates += "$env:LOCALAPPDATA\Programs\Python\Python$version\python.exe", "$env:ProgramFiles\Python$version\python.exe"
    }
    $py = Get-Program 'py.exe'
    if ($py) {
        foreach ($version in @('-3.12', '-3.13', '-3.11', '-3.14')) {
            $candidate = & $py $version -c 'import sys; print(sys.executable)' 2>$null
            if ($LASTEXITCODE -eq 0) { $candidates += $candidate }
        }
    }
    foreach ($candidate in ($candidates | Select-Object -Unique)) {
        if ($candidate -and $candidate -notmatch '\\WindowsApps\\python\.exe$' -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            & $candidate -c 'import sys, venv; sys.exit(not ((3, 11) <= sys.version_info[:2] < (3, 15)))' 2>$null
            if ($LASTEXITCODE -eq 0) { return $candidate }
        }
    }
    return $null
}

function Find-Node {
    $paths = @(Get-Command node.exe -CommandType Application -All -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
    $paths += "$env:ProgramFiles\nodejs\node.exe", "$env:LOCALAPPDATA\Programs\nodejs\node.exe"
    foreach ($path in ($paths | Select-Object -Unique)) {
        if ($path -and (Test-Path -LiteralPath $path -PathType Leaf)) {
            & $path -e 'const [major,minor]=process.versions.node.split(`.`).map(Number);process.exit(major>22||(major===22&&minor>=12)?0:1)' 2>$null
            if ($LASTEXITCODE -eq 0) { return $path }
        }
    }
    return $null
}

function Listen-Info([int]$Port) {
    foreach ($line in (& "$env:SystemRoot\System32\netstat.exe" -ano)) {
        $columns = $line.Trim() -split '\s+'
        if ($columns.Count -ge 5 -and $columns[0] -eq 'TCP' -and $columns[1].EndsWith(":$Port") -and $columns[2] -in @('0.0.0.0:0', '[::]:0')) {
            [PSCustomObject]@{ Address = $columns[1]; Owner = [int]$columns[4] }
        }
    }
}

function Read-Local([string]$Uri, [hashtable]$Headers = @{}) {
    $request = [Net.HttpWebRequest]::Create($Uri)
    $request.Proxy = $null
    $request.AllowAutoRedirect = $false
    $request.Timeout = 3500
    $request.ReadWriteTimeout = 3500
    foreach ($key in $Headers.Keys) { $request.Headers[$key] = $Headers[$key] }
    try {
        $response = $request.GetResponse()
        try {
            if ([int]$response.StatusCode -ne 200) { return $null }
            $reader = [IO.StreamReader]::new($response.GetResponseStream())
            try { return $reader.ReadToEnd() } finally { $reader.Dispose() }
        } finally { $response.Dispose() }
    } catch [Net.WebException] {
        if ($_.Exception.Response) { $_.Exception.Response.Dispose() }
        return $null
    }
}

function Read-Tags {
    $raw = Read-Local "$ollamaUrl/api/tags"
    if ($raw) {
        try {
            $value = ConvertFrom-Json -InputObject $raw
            if ($null -ne $value -and $value.PSObject.Properties['models']) { return $value }
        } catch { return $null }
    }
    return $null
}

function Wait-Ready([string]$Label, [scriptblock]$Check, [System.Diagnostics.Process]$Service, [int]$Seconds = 60) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    do {
        if ($Service -and $Service.HasExited) { throw "$Label exited during startup. Check its $session logs in $logs." }
        if (& $Check) { return }
        Start-Sleep -Milliseconds 800
    } while ((Get-Date) -lt $deadline)
    throw "$Label did not become ready. Check the service logs in $logs, then run start.bat again."
}

function Get-ManagedProcess($Record) {
    if ($null -eq $Record) { return $null }
    try {
        $process = Get-Process -Id $Record.id -ErrorAction Stop
        if ([string]($process.StartTime.ToUniversalTime().Ticks) -eq $Record.started) { return $process }
    } catch { return $null }
    return $null
}

function Confirm-Port([int]$Port, [System.Diagnostics.Process]$Process) {
    $listeners = @(Listen-Info $Port)
    if (-not $listeners.Count -or $null -eq $Process) { return $false }
    foreach ($listener in $listeners) {
        if ($listener.Address -ne "127.0.0.1:$Port") { return $false }
        if ($listener.Owner -eq $Process.Id) { continue }
        # The Windows venv redirector spawns the interpreter that owns the socket.
        if ($Port -ne 8000) { return $false }
        Add-Type -AssemblyName System.Management
        $query = [System.Management.ManagementObjectSearcher]::new("SELECT ParentProcessId FROM Win32_Process WHERE ProcessId=$($listener.Owner)")
        try { $parent = $query.Get() | Select-Object -ExpandProperty ParentProcessId -First 1 }
        finally { $query.Dispose() }
        if ($parent -ne $Process.Id) { return $false }
    }
    return $true
}

function Process-Record([System.Diagnostics.Process]$Process) {
    return @{ id = $Process.Id; started = [string]($Process.StartTime.ToUniversalTime().Ticks) }
}

function Get-BackendFingerprint {
    $files = Get-ChildItem -LiteralPath $backend -File | Where-Object {
        ($_.Extension -eq '.py' -and $_.Name -notlike 'test_*') -or $_.Name -in @('pyproject.toml', 'uv.lock')
    } | Sort-Object Name
    Get-Fingerprint (($files | ForEach-Object { "$($_.Name) $(Get-ContentHash $_.FullName)" }) -join "`n")
}

function Confirm-BackendIdle([hashtable]$Authorization) {
    $payload = Read-Local "$backendUrl/health"
    if ($null -eq $payload) { throw 'The running backend did not report its status.' }
    $status = ConvertFrom-Json -InputObject $payload
    if ($status.PSObject.Properties['model_busy']) {
        if ($status.model_busy) { throw 'The backend update is waiting for a model operation to finish. Run start.bat again when it finishes.' }
        return
    }
    # Older backends can report in-flight extraction through the persisted runs API.
    $payload = Read-Local "$backendUrl/api/workspaces" $Authorization
    if ($null -eq $payload) { throw 'The running backend did not report its workspaces.' }
    foreach ($workspace in (ConvertFrom-Json -InputObject $payload)) {
        $payload = Read-Local "$backendUrl/api/workspaces/$($workspace.id)/runs" $Authorization
        if ($null -eq $payload) { throw 'The running backend did not report its extraction runs.' }
        if ((ConvertFrom-Json -InputObject $payload) | Where-Object { $_ -and $_.status -in @('queued', 'running') }) {
            throw 'The backend update is waiting for an extraction to finish. Run start.bat again when it finishes.'
        }
    }
}

function Resolve-DataDirectory {
    if ($env:RFP_DATA_DIR) {
        if ([IO.Path]::IsPathRooted($env:RFP_DATA_DIR)) { return [IO.Path]::GetFullPath($env:RFP_DATA_DIR) }
        return [IO.Path]::GetFullPath((Join-Path $backend $env:RFP_DATA_DIR))
    }
    $legacy = Join-Path $root 'data'
    $default = Join-Path $backend 'data'
    $legacyExists = Test-Path -LiteralPath (Join-Path $legacy 'pilot.sqlite3')
    $defaultExists = Test-Path -LiteralPath (Join-Path $default 'pilot.sqlite3')
    if ($legacyExists -and $defaultExists) { throw 'Data exists in both data and backend\data. Set RFP_DATA_DIR to the dataset you want to open.' }
    if ($legacyExists) { return $legacy }
    return $default
}

function Model-Tag([string]$Name, [string]$Default) {
    if (-not $Name) { return $Default }
    if ($Name -notmatch '^[A-Za-z0-9][A-Za-z0-9._:/-]*$' -or $Name -match '(?:[:.-])cloud$') { throw 'Use a valid local Ollama model name in RFP_LLM and RFP_EMBED.' }
    if (($Name -split '/')[-1] -notlike '*:*') { return "${Name}:latest" }
    return $Name
}

function Confirm-Models($Tags, [string[]]$Models) {
    $names = @($Tags.models | ForEach-Object { $_.name })
    foreach ($name in ($Models | Select-Object -Unique)) {
        if ($names -notcontains $name) {
            Write-Status "Downloading Ollama model $name. This can take several minutes."
            Invoke-Logged $ollama @('pull', $name) $root "ollama-pull-$($name -replace '[^a-zA-Z0-9_-]', '-')"
            $fresh = Read-Tags
            if (-not $fresh) { throw 'Ollama became unavailable after a model download.' }
            $names = @($fresh.models | ForEach-Object { $_.name })
            if ($names -notcontains $name) { throw "Ollama did not report $name after the download." }
        }
    }
}

function Configure-Ocr {
    $configured = $env:TESSERACT_CMD
    $tesseractPaths = @("$env:ProgramFiles\Tesseract-OCR\tesseract.exe", "${env:ProgramFiles(x86)}\Tesseract-OCR\tesseract.exe", "$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe")
    if ($configured) {
        $tesseract = Get-Program $configured
        if (-not $tesseract) { throw 'TESSERACT_CMD does not identify a working program. Correct it before starting.' }
    } else {
        $tesseract = Get-Program 'tesseract.exe' $tesseractPaths
        if (-not $tesseract) { Install-Package 'UB-Mannheim.TesseractOCR' 'Tesseract OCR'; $tesseract = Get-Program 'tesseract.exe' $tesseractPaths }
        if (-not $tesseract) { throw 'Tesseract OCR was not found after installation. Set TESSERACT_CMD to its executable.' }
    }
    $env:TESSERACT_CMD = $tesseract
    $languages = & $tesseract --list-langs 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'Tesseract could not list its language data. Check TESSDATA_PREFIX and the Tesseract installation.' }
    $requested = 'eng'
    if ($env:OCR_LANG) { $requested = $env:OCR_LANG }
    foreach ($language in ($requested -split '\+')) {
        if ($languages -notcontains $language) { throw "Tesseract is missing the '$language' trained data. Install that language or correct OCR_LANG." }
    }
    if ($env:ENABLE_LEGACY_CONVERSION -eq '1') {
        $officePaths = @("$env:ProgramFiles\LibreOffice\program\soffice.exe", "${env:ProgramFiles(x86)}\LibreOffice\program\soffice.exe")
        if ($env:SOFFICE_PATH) { $office = Get-Program $env:SOFFICE_PATH }
        else {
            $office = Get-Program 'soffice.exe' $officePaths
            if (-not $office) { Install-Package 'TheDocumentFoundation.LibreOffice' 'LibreOffice'; $office = Get-Program 'soffice.exe' $officePaths }
        }
        if (-not $office) { throw 'Legacy conversion is enabled but LibreOffice was not found. Set SOFFICE_PATH to its executable.' }
        $env:SOFFICE_PATH = $office
    }
}

function Prepare-Backend {
    $python = Join-Path $backend '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        $basePython = Find-Python
        if (-not $basePython) { Install-Package 'Python.Python.3.12' 'Python 3.12'; $basePython = Find-Python }
        if (-not $basePython) { throw 'A compatible Python installation was not found. Python 3.11 through 3.14 is supported.' }
        Write-Status 'Creating the backend virtual environment.'
        Invoke-Logged $basePython @('-m', 'venv', '.venv') $backend 'python-venv'
    }
    $requirements = Join-Path $backend 'pyproject.toml'
    $stamp = Join-Path $backend '.venv\.requirements.sha256'
    $hash = Get-ContentHash $requirements
    $requirementsCommand = 'import tomllib; print(*tomllib.load(open(''pyproject.toml'',''rb''))[''project''][''dependencies''],sep=chr(10))'
    Push-Location -LiteralPath $backend
    try {
        $packages = & $python -c $requirementsCommand 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $packages) { throw 'The virtual environment is unusable or pyproject.toml could not be read. Repair Python and recreate backend\.venv.' }
    } finally { Pop-Location }
    & $python -c 'import fastapi,uvicorn,python_multipart,pydantic,httpx,pymupdf,docx,openpyxl,pptx,PIL,pytesseract,xlrd,reportlab' 2>$null
    $importsOk = $LASTEXITCODE -eq 0
    if (-not $importsOk -or -not (Test-Path -LiteralPath $stamp) -or [IO.File]::ReadAllText($stamp) -ne $hash) {
        Write-Status 'Checking and installing backend dependencies.'
        Invoke-Logged $python (@('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input', '--retries', '2') + @($packages)) $backend 'pip-install'
        Invoke-Logged $python @('-m', 'pip', 'check') $backend 'pip-check'
        Save-Text $stamp $hash
    }
    return $python
}

function Prepare-Frontend {
    $node = Find-Node
    if (-not $node) { Install-Package 'OpenJS.NodeJS.LTS' 'Node.js LTS'; $node = Find-Node }
    if (-not $node) { throw 'Node.js 22.12 or later was not found after installation.' }
    $env:Path = "$(Split-Path -Parent $node);$env:Path"
    $lock = Join-Path $frontend 'package-lock.json'
    $package = Join-Path $frontend 'package.json'
    $stamp = Join-Path $frontend 'node_modules\.dependencies.sha256'
    $hash = (Get-ContentHash $lock) + (Get-ContentHash $package)
    if (-not (Test-Path -LiteralPath (Join-Path $frontend 'node_modules\vite\bin\vite.js')) -or -not (Test-Path -LiteralPath $stamp) -or [IO.File]::ReadAllText($stamp) -ne $hash) {
        if (-not (Get-Program 'npm.cmd')) { throw 'npm was not found. Repair the Node.js installation and run start.bat again.' }
        Write-Status 'Installing locked frontend dependencies.'
        Invoke-Logged $env:ComSpec @('/d', '/c', 'npm.cmd ci --include=dev --no-audit --no-fund --fetch-retries=2') $frontend 'npm-ci'
        Save-Text $stamp $hash
    }
    return $node
}

$mutex = [Threading.Mutex]::new($false, "Local\BidWorkspace-$(Get-Fingerprint $root.ToLowerInvariant())")
$acquired = $false
$exitCode = 0
try {
    try { $acquired = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $acquired = $true }
    if (-not $acquired) { throw 'Another Bid Workspace startup is in progress. Wait for that launcher to finish.' }
    [void][IO.Directory]::CreateDirectory($logs)
    if ($ShowApiToken) { Write-Output (Get-ApiToken); return }

    Update-Path
    Write-Status 'Checking Bid Workspace services.'
    $env:RFP_DATA_DIR = Resolve-DataDirectory
    $env:RFP_LLM = Model-Tag $env:RFP_LLM 'qwen3.5:4b'
    $env:RFP_EMBED = Model-Tag $env:RFP_EMBED 'qwen3-embedding:4b'
    $ollamaSetting = $env:OLLAMA_URL
    if (-not $ollamaSetting) { $ollamaSetting = 'http://127.0.0.1:11434' }
    [Uri]$ollamaAddress = $ollamaSetting
    if ($ollamaAddress.Scheme -ne 'http' -or $ollamaAddress.Host -notin @('127.0.0.1', 'localhost', '[::1]') -or $ollamaAddress.AbsolutePath -ne '/' -or $ollamaAddress.Query -or $ollamaAddress.Fragment -or $ollamaAddress.UserInfo) { throw 'OLLAMA_URL must be a local HTTP address with no path or credentials.' }
    if ($ollamaAddress.Port -in @(5173, 8000)) { throw 'Use an Ollama port other than 5173 or 8000.' }
    $ollamaUrl = $ollamaAddress.GetLeftPart([UriPartial]::Authority)
    $env:OLLAMA_URL = $ollamaUrl
    $env:OLLAMA_HOST = "$($ollamaAddress.Host):$($ollamaAddress.Port)"
    $configuration = Get-Fingerprint (ConvertTo-Json -Compress -InputObject @($env:RFP_DATA_DIR, $env:RFP_LLM, $env:RFP_EMBED, $env:OLLAMA_URL, $env:OCR_LANG, $env:ENABLE_LEGACY_CONVERSION, $env:RFP_PDF_FONT, $env:TESSDATA_PREFIX, $env:RFP_CONTEXT, $env:RFP_OUTPUT, $env:RFP_STREAM_IDLE, $env:RFP_MODEL_DEADLINE, $env:RFP_REASONING, $env:RFP_KEEP_ALIVE, $env:RFP_VISUAL_REVIEW, $env:RFP_VISUAL_PAGES))
    $saved = $null
    if (Test-Path -LiteralPath $stateFile -PathType Leaf) {
        try { $saved = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($stateFile)) } catch { Write-Status 'The previous service registry could not be read.' }
    }
    $backendProcess = if ($saved -and $saved.PSObject.Properties['backend']) { Get-ManagedProcess $saved.backend }
    $frontendProcess = if ($saved -and $saved.PSObject.Properties['frontend']) { Get-ManagedProcess $saved.frontend }
    foreach ($endpoint in @(@{ Port = 8000; Process = $backendProcess }, @{ Port = 5173; Process = $frontendProcess })) {
        $listeners = @(Listen-Info $endpoint.Port)
        if ($listeners.Count -and -not (Confirm-Port $endpoint.Port $endpoint.Process)) {
            throw "Port $($endpoint.Port) is in use (PID $($listeners[0].Owner)). Close the application using that port and run start.bat again."
        }
        if ($endpoint.Process -and -not $listeners.Count) { throw "A previous service for port $($endpoint.Port) is still running without listening. Close PID $($endpoint.Process.Id) and run start.bat again." }
    }
    if (($backendProcess -or $frontendProcess) -and $saved.configuration -ne $configuration) { throw 'The running services use different settings. Close the existing Bid Workspace services before changing configuration.' }
    $backendFingerprint = Get-BackendFingerprint
    $env:RFP_API_TOKEN = Get-ApiToken
    $authorization = @{ Authorization = "Bearer $env:RFP_API_TOKEN" }
    $restartBackend = $backendProcess -and (-not $saved.PSObject.Properties['backend_code'] -or $saved.backend_code -ne $backendFingerprint)
    if ($backendProcess) {
        if ($null -eq (Read-Local "$backendUrl/api/workspaces" $authorization)) { throw 'The running backend rejected the launcher credential or is unhealthy. Close it and run start.bat again.' }
    }

    $ollamaPaths = @("$env:LOCALAPPDATA\Programs\Ollama\ollama.exe", "$env:ProgramFiles\Ollama\ollama.exe")
    $ollama = Get-Program 'ollama.exe' $ollamaPaths
    if (-not $ollama) { Install-Package 'Ollama.Ollama' 'Ollama'; $ollama = Get-Program 'ollama.exe' $ollamaPaths }
    if (-not $ollama) { throw 'Ollama was not found after installation. Repair the Ollama installation.' }
    $tags = Read-Tags
    if (-not $tags) {
        $listener = @(Listen-Info $ollamaAddress.Port)
        if ($listener.Count) { throw "Ollama did not respond on port $($ollamaAddress.Port), which is occupied by PID $($listener[0].Owner)." }
        Write-Status 'Starting Ollama.'
        if (-not $env:OLLAMA_NUM_PARALLEL) { $env:OLLAMA_NUM_PARALLEL = '1' }
        if (-not $env:OLLAMA_MAX_LOADED_MODELS) { $env:OLLAMA_MAX_LOADED_MODELS = '1' }
        if (-not $env:OLLAMA_FLASH_ATTENTION) { $env:OLLAMA_FLASH_ATTENTION = '1' }
        if (-not $env:OLLAMA_NO_CLOUD) { $env:OLLAMA_NO_CLOUD = '1' }
        $null = Start-Logged $ollama @('serve') $root 'ollama'
        # Ollama's Windows installer can start its own server at the same time.
        Wait-Ready 'Ollama' { [bool](Read-Tags) } $null 60
        $tags = Read-Tags
        if (-not $tags) { throw 'Ollama responded and then became unavailable. Check its logs and retry.' }
    } else { Write-Status 'Reusing the running Ollama service.' }
    if (-not $backendProcess -or $restartBackend) { Configure-Ocr; $python = Prepare-Backend }
    if (-not $frontendProcess) { $node = Prepare-Frontend }
    $client = @{ 'X-RFP-Client' = 'local-workspace' }
    if ($restartBackend) {
        Confirm-BackendIdle $authorization
        if (-not (Confirm-Port 8000 $backendProcess)) { throw 'The backend port changed owners during startup.' }
        Write-Status 'Updating the running backend to match the workspace code.'
        & "$env:SystemRoot\System32\taskkill.exe" /PID $backendProcess.Id /T /F | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'The outdated backend could not be stopped.' }
        Wait-Ready 'Backend port' { -not @(Listen-Info 8000).Count } $null 15
        $backendProcess = $null
    }
    $warmModel = -not $backendProcess
    if ($backendProcess) {
        Write-Status 'Reusing the running backend.'
    } else {
        Write-Status 'Starting the backend.'
        $backendProcess = Start-Logged $python @('-m', 'uvicorn', 'main:app', '--host', '127.0.0.1', '--port', '8000', '--no-access-log') $backend 'backend'
        $created.Add($backendProcess)
        Wait-Ready 'Backend' { ($null -ne (Read-Local "$backendUrl/health")) -and ($null -ne (Read-Local "$backendUrl/api/workspaces" $authorization)) } $backendProcess
        if (-not (Confirm-Port 8000 $backendProcess)) { throw 'The backend port is not owned by the launched process.' }
    }
    $health = ConvertFrom-Json -InputObject (Read-Local "$backendUrl/health")
    $activeEmbedding = Model-Tag $health.embedding $env:RFP_EMBED
    $activeModel = $null
    if ($health.provider -ne 'claude') { $activeModel = Model-Tag $health.model 'qwen3.5:4b' }
    $tags = Read-Tags
    if (-not $tags) { throw 'Ollama stopped before models could be verified.' }
    $startupModels = @($activeModel, $activeEmbedding) | Where-Object { $_ }
    Confirm-Models $tags $startupModels
    if ($activeModel -and $warmModel -and $env:RFP_WARMUP -ne '0') {
        Write-Status "Warming $activeModel in Ollama."
        $env:RFP_START_ACTIVE_MODEL = $activeModel
        Invoke-Logged $python @('-c', '"import os; from ai import Ollama; model=Ollama(os.environ.get(''RFP_START_ACTIVE_MODEL'')); model.warm(); model.close()"') $backend 'ollama-warmup'
    }
    if ($frontendProcess) { Write-Status 'Reusing the running frontend.' }
    else {
        Write-Status 'Starting the frontend.'
        $frontendProcess = Start-Logged $node @('node_modules/vite/bin/vite.js', '--clearScreen', 'false') $frontend 'frontend'
        $created.Add($frontendProcess)
    }
    Wait-Ready 'Frontend and API proxy' { ($null -ne (Read-Local $frontendUrl)) -and ($null -ne (Read-Local "$frontendUrl/api/workspaces" $client)) } $frontendProcess
    if (-not (Confirm-Port 5173 $frontendProcess)) { throw 'The frontend port is not owned by the launched process.' }
    Save-Text $stateFile (ConvertTo-Json -Compress @{ configuration = $configuration; backend_code = $backendFingerprint; backend = (Process-Record $backendProcess); frontend = (Process-Record $frontendProcess) })
    $created.Clear()

    Write-Status 'Bid Workspace is ready.'
    Write-Host "Frontend: $frontendUrl"
    Write-Host "Backend API: $backendUrl/api"
    Write-Host "API Testing: $backendUrl/docs"
    if (-not $NoBrowser) {
        try { Start-Process -FilePath $frontendUrl } catch { Write-Status 'Windows could not open the default browser. Open the frontend address above.' }
    }
} catch {
    $exitCode = 1
    $failure = "Startup failed. $($_.Exception.Message)"
    if (Test-Path -LiteralPath $logs) { Write-Status $failure } else { Write-Host $failure }
    foreach ($process in $created) {
        try {
            if (-not $process.HasExited) { & "$env:SystemRoot\System32\taskkill.exe" /PID $process.Id /T /F 2>$null | Out-Null }
        } catch { Write-Status "Could not stop the service started by this run (PID $($process.Id))." }
    }
} finally {
    if ($acquired) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
exit $exitCode
