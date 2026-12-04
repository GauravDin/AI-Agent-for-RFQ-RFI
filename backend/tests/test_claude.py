import json
import os

import httpx
import pytest

from ai import ModelError, Ollama
from claude import Claude, protect, unprotect
from extraction import Selections


def events(output=None, stop='end_turn'):
    items = [{'type':'message_start','message':{'usage':{'input_tokens':42}}}]
    items.append({'type':'content_block_delta','delta':{'type':'thinking_delta','thinking':'ignored'}})
    if output is not None:
        text = json.dumps(output)
        for part in (text[:10],text[10:]):
            items.append({'type':'content_block_delta','delta':{'type':'text_delta','text':part}})
    if stop is not None:
        items.extend([{'type':'message_delta','delta':{'stop_reason':stop},'usage':{'output_tokens':12}},
                      {'type':'message_stop'}])
    return httpx.Response(200, text=''.join(f'data: {json.dumps(item)}\n\n' for item in items))


def with_transport(adapter, handler):
    headers = adapter.client.headers.copy()
    adapter.client.close()
    adapter.client = httpx.Client(headers=headers, transport=httpx.MockTransport(handler))
    return adapter


@pytest.mark.skipif(os.name != 'nt', reason='Windows DPAPI')
def test_protected_key_round_trip():
    key = 'sk-ant-local-encryption-check'
    saved = protect(key)
    assert key not in saved
    assert unprotect(saved) == key


@pytest.mark.parametrize('name,thinking', [('claude-opus-5-5','adaptive'),('claude-sonnet-5-5','between_tools')])
def test_claude_uses_documented_api_and_structured_stream(name,thinking):
    def response(request):
        assert request.url.host == 'api.anthropic.com'
        assert request.headers['x-api-key'] == 'test-key'
        assert request.headers['anthropic-version'] == '2023-06-01'
        if request.method == 'GET':
            assert request.url.path == f'/v1/models/{name}'
            assert not request.content
            return httpx.Response(200,json={'id':name})
        assert request.url.path == '/v1/messages'
        body=json.loads(request.content)
        assert body['model']==name and body['stream'] is True
        assert body['thinking']['type']==thinking
        assert 'temperature' not in body
        text_schema=body['output_config']['format']['schema']
        assert text_schema['additionalProperties'] is False
        assert 'maxItems' not in text_schema['properties']['items']
        assert 'minimum' not in text_schema['$defs']['Selection']['properties']['i']
        assert body['messages'][0]['content'][0]['source']['media_type']=='image/jpeg'
        return events({'items':[{'i':1,'type':'requirement'}]})
    model=with_transport(Claude(name,'test-key',Ollama()),response)
    try:
        model.validate_access()
        assert model.generate(Selections,'Classify',{'rows':[]},image=b'jpg').items[0].i==1
        assert model.last_metrics['eval_count']==12 and model.last_metrics['prompt_eval_count']==42
    finally:
        model.close()


@pytest.mark.parametrize('stop,output,code', [('end_turn',{'items':[{'i':0,'type':'requirement'}]},'schema_error'),
    (None,{'items':[]},'incomplete_stream'), ('max_tokens',{'items':[]},'truncated'),
    ('end_turn',None,'empty_output'), ('refusal',None,'refusal')])
def test_claude_preserves_extraction_failure_codes(stop,output,code):
    def response(_): return events(output,stop)
    model=with_transport(Claude('claude-sonnet-5-5','test-key',Ollama()),response)
    try:
        with pytest.raises(ModelError) as error:
            model.generate(Selections,'Classify',{})
        assert error.value.code==code
    finally:
        model.close()
