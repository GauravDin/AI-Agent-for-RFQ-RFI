"""Anthropic Messages adapter and Windows user-scoped API key protection."""
import base64
import ctypes
import json
import os
import time
from ctypes import wintypes

import httpx

from ai import Draft, IssueList, ModelError, SYSTEM, estimate_tokens

CLAUDE_MODELS = {
    'claude-opus-5-5': 'Claude Opus 5.5',
    'claude-sonnet-5-5': 'Claude Sonnet 5.5',
}
API = 'https://api.anthropic.com/v1'


class DataBlob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]


def crypt_key(raw, decrypt=False):
    if os.name != 'nt':
        raise ModelError('Saving a Claude key requires Windows credential protection', 'configuration')
    crypto = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    call = crypto.CryptUnprotectData if decrypt else crypto.CryptProtectData
    call.argtypes = [ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                     ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob)]
    call.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(raw)
    source = DataBlob(len(raw), ctypes.addressof(buffer))
    result = DataBlob()
    # CRYPTPROTECT_UI_FORBIDDEN. The default protection scope is the current user.
    if not call(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ModelError('Windows could not open or protect the Claude API key. Paste the key again.', 'configuration')
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        if decrypt:
            ctypes.memset(result.data, 0, result.size)
        kernel.LocalFree(result.data)


def protect(key):
    return base64.b64encode(crypt_key(key.encode('ascii'))).decode('ascii')


def unprotect(ciphertext):
    try:
        return crypt_key(base64.b64decode(ciphertext, validate=True), decrypt=True).decode('ascii')
    except (ValueError, TypeError):
        raise ModelError('The saved Claude API key cannot be read. Paste the key again.', 'configuration') from None


UNSUPPORTED_CONSTRAINTS = {'minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum',
                           'multipleOf', 'minLength', 'maxLength', 'maxItems'}


def api_schema(node):
    # Claude constrains structure. Pydantic still enforces the original value and size limits.
    simplified = {name: value for name, value in node.items()
                  if name not in UNSUPPORTED_CONSTRAINTS and (name != 'minItems' or value in (0, 1))}
    for name in ('properties', '$defs'):
        if name in simplified:
            simplified[name] = {key: api_schema(value) for key, value in simplified[name].items()}
    for name in ('anyOf', 'allOf'):
        if name in simplified:
            simplified[name] = [api_schema(value) for value in simplified[name]]
    if isinstance(simplified.get('items'), dict):
        simplified['items'] = api_schema(simplified['items'])
    if simplified.get('type') == 'object':
        simplified['additionalProperties'] = False
    return simplified


def provider_error(kind):
    messages = {
        'authentication_error': ('Claude rejected the API key. Check it in AI Configuration.', 'configuration'),
        'permission_error': ('The Claude API key does not have access to this model.', 'configuration'),
        'not_found_error': ('Claude did not expose this model to the configured API key.', 'model_missing'),
        'billing_error': ('Claude requires an active API billing balance.', 'configuration'),
        'rate_limit_error': ('Claude API rate limit reached. Wait before resuming.', 'rate_limited'),
        'invalid_request_error': ('Claude rejected the structured request. Check the model configuration.', 'configuration'),
        'overloaded_error': ('Claude is temporarily overloaded. Resume when it is available.', 'unavailable'),
    }
    return ModelError(*messages.get(kind, ('Claude API is unavailable. Check the connection and try again.', 'unavailable')))


HTTP_ERRORS = {400:'invalid_request_error', 401:'authentication_error', 402:'billing_error',
               403:'permission_error', 404:'not_found_error', 429:'rate_limit_error', 529:'overloaded_error'}


def check_response(response):
    if response.is_error:
        kind = HTTP_ERRORS.get(response.status_code)
        if response.status_code == 400:
            # Anthropic can report a credit problem as invalid_request_error.
            # Classify it without returning the provider response or the submitted request.
            response.read()
            if 'credit balance' in response.text.lower():
                kind = 'billing_error'
        raise provider_error(kind)


class Claude:
    def __init__(self, model, key, local):
        self.model = model
        self.local = local
        self.context, self.output, self.deadline = local.context, local.output, local.deadline
        self.client = httpx.Client(timeout=local.client.timeout, trust_env=False, headers={
            'x-api-key': key, 'anthropic-version': '2023-06-01', 'content-type': 'application/json',
        })
        self.last_metrics = {}

    def close(self):
        try:
            self.client.close()
        finally:
            self.local.close()

    def validate_access(self):
        try:
            response = self.client.get(f'{API}/models/{self.model}', timeout=15)
            check_response(response)
            if response.json().get('id') != self.model:
                raise provider_error('not_found_error')
        except httpx.TimeoutException:
            raise ModelError('Claude did not respond while checking access.', 'timeout') from None
        except (httpx.HTTPError, ValueError, AttributeError):
            raise provider_error(None) from None

    def identity(self):
        return {self.model: f'anthropic:{self.model}'}

    def supports_vision(self):
        return True

    def generate(self, schema, task, data, *, think=False, output=None, image=None):
        self.last_metrics = {}
        source = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
        if estimate_tokens(SYSTEM + task + source) + (1800 if image else 0) + 256 > (
            max(16384, self.context) if schema in (Draft, IssueList) else self.context
        ):
            raise ModelError('Source exceeds the configured prompt budget', 'context_budget')
        content = [{'type':'text', 'text':source}]
        if image:
            content.insert(0, {'type':'image','source':{
                'type':'base64', 'media_type':'image/jpeg', 'data':base64.b64encode(image).decode('ascii'),
            }})
        adaptive = think or self.model == 'claude-opus-5-5'
        limit = min(output or self.output, self.output)
        payload = {
            'model':self.model, 'stream':True, 'max_tokens':limit + (2048 if think else 1024 if adaptive else 0),
            'system':SYSTEM + '\n' + task, 'messages':[{'role':'user', 'content':content}],
            'thinking':{'type':'adaptive','display':'omitted'} if adaptive else {'type':'between_tools'},
            'output_config':{'effort':'medium' if think else 'low',
                             'format':{'type':'json_schema','schema':api_schema(schema.model_json_schema())}},
        }
        return self.stream_result(schema, payload)

    def stream_result(self, schema, payload):
        start = time.monotonic()
        first, stop = None, None
        parts, usage, size = [], {}, 0
        finished = False
        try:
            with self.client.stream('POST', f'{API}/messages', json=payload) as response:
                check_response(response)
                for line in response.iter_lines():
                    if time.monotonic() - start > self.deadline:
                        raise ModelError('Claude exceeded the generation deadline', 'deadline')
                    if not line.startswith('data:'):
                        continue
                    event = json.loads(line[5:])
                    kind = event.get('type')
                    if kind == 'error':
                        raise provider_error(event.get('error', {}).get('type'))
                    if kind == 'message_start':
                        usage.update(event.get('message', {}).get('usage') or {})
                    if kind == 'message_delta':
                        stop = event.get('delta', {}).get('stop_reason')
                        usage.update(event.get('usage') or {})
                    if kind == 'content_block_delta' and event.get('delta', {}).get('type') == 'text_delta':
                        if first is None:
                            first = time.monotonic() - start
                        chunk = event['delta']['text']
                        size += len(chunk)
                        if size > max(64_000, payload['max_tokens'] * 24):
                            raise ModelError('Claude exceeded the output limit', 'truncated')
                        parts.append(chunk)
                    if kind == 'message_stop':
                        finished = True
                        break
        except httpx.TimeoutException:
            raise ModelError('Claude timed out while streaming a response', 'timeout') from None
        except httpx.HTTPError:
            raise provider_error(None) from None
        except (ValueError, AttributeError, KeyError, TypeError):
            raise ModelError('Claude returned an invalid stream event', 'stream_error') from None
        self.last_metrics = {'done_reason':stop, 'wall_seconds':round(time.monotonic()-start,3),
                             'first_token_seconds':round(first,3) if first is not None else None,
                             'prompt_eval_count':usage.get('input_tokens',0), 'eval_count':usage.get('output_tokens',0)}
        if not finished or stop is None:
            raise ModelError('Claude stopped streaming before completion', 'incomplete_stream')
        if stop == 'max_tokens':
            raise ModelError('Claude reached the output token budget', 'truncated')
        if stop == 'refusal':
            raise ModelError('Claude declined this request. Review the source manually.', 'refusal')
        if stop not in ('end_turn', 'stop_sequence'):
            raise ModelError('Claude returned an unexpected stop reason', 'stream_error')
        text = ''.join(parts).strip()
        if not text:
            raise ModelError('Claude completed without visible output', 'empty_output')
        try:
            return schema.model_validate_json(text)
        except ValueError:
            raise ModelError('Claude output did not match the requested schema', 'schema_error') from None
