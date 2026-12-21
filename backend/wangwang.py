"""Read 1688 member names at the boundary between shop data and the ERP."""
import base64
import binascii
import re
from urllib.parse import unquote

_WRAPPER=re.compile(r"LOGINID_([A-Za-z0-9+/=%_-]{2,512})_LOGINID")


def account(value):
    """Accept plain names and canonical UTF-8 login ID envelopes only.

    An account is case sensitive. The inner text can be URL escaped, and a
    literal '+' in base64 is data, never form-url-encoded whitespace.
    """
    if not isinstance(value,str) or len(value)>540:return ""
    name=value.strip()
    if name.startswith("LOGINID_"):
        match=_WRAPPER.fullmatch(name)
        if not match:return ""
        payload=unquote(match[1])
        try:
            body=payload+"="*(-len(payload)%4)
            raw=base64.b64decode(body,validate=True)
            canonical=base64.b64encode(raw).decode("ascii")
            if payload not in (canonical,canonical.rstrip("=")):return ""
            name=raw.decode("utf-8")
        except (ValueError,UnicodeError,binascii.Error):return ""
    if not 1<=len(name)<=200 or not name.isprintable() or name!=name.strip():return ""
    if name.startswith("LOGINID_") or "*" in name or name.lower() in ("-","未知","匿名","null","none"):return ""
    return name
