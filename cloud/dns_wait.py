"""Run as a Certbot manual authentication hook inside the certificate container."""
import os,re,time
from pathlib import Path
domain=os.getenv("CERTBOT_IDENTIFIER") or os.environ["CERTBOT_DOMAIN"]
value=os.environ["CERTBOT_VALIDATION"]
target=Path("/acme/work")/"current-dns.txt"
if domain!=os.environ["PUBLIC_NAME"] or not re.fullmatch("[a-zA-Z0-9_-]{40,96}",value):
    raise SystemExit("Unexpected DNS request")
target.write_text(value+"\n",encoding="ascii")
for _ in range(3600):
    ready=target.with_name("verified-dns.txt")
    if ready.is_file() and ready.read_text("ascii").strip()==value:
        raise SystemExit(0)
    time.sleep(2)
raise SystemExit("No matching verification event within 2 hours")
