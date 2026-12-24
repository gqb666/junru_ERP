import pytest
from backend.mcp_import import parse
from backend.core import Rule


def test_imports_standard_mcp_json_and_extracts_transport_and_token():
    rows=parse({'mcpServers':{'资料':{'url':'https://example.com/mcp','headers':{'Authorization':'Bearer secret'}}}})
    assert rows[0]['url'].endswith('/mcp') and rows[0]['transport']=='https' and rows[0]['token']=='secret'


@pytest.mark.parametrize('value',[{'mcpServers':{}},{'mcpServers':{'x':{'url':'file:///tmp/a'}}},{'mcpServers':{'x':{'url':'https://u:p@example.com'}}}])
def test_import_rejects_invalid_mcp_entries(value):
    with pytest.raises(Rule):parse(value)
