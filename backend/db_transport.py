"""远程 MySQL 只允许验证过的 TLS。默认系统根证书和主机名，或管理员预先核实的服务器叶证书指纹。"""
import hashlib
import hmac
import os
import re
import ssl
from pathlib import Path

def pinned_value(server_cert, sha256):
    if server_cert and sha256:
        raise ValueError("服务器公开证书和指纹二选一")
    if server_cert:
        pem=Path(server_cert).read_text(encoding="ascii")
        if "PRIVATE KEY" in pem or pem.count("-----BEGIN CERTIFICATE-----") != 1:
            raise ValueError("只接受一个服务器公开证书")
        der=ssl.PEM_cert_to_DER_cert(pem.rstrip(chr(0)).strip())
        return hashlib.sha256(der).hexdigest()
    digest=sha256.replace(":","").strip().lower()
    if not re.fullmatch("[0-9a-f]{64}",digest):
        raise ValueError("请填写从服务器管理员独立核实的 SHA-256 证书指纹")
    return digest

class PinnedContext(ssl.SSLContext):
    """只信任事先指定的完整叶证书，核验发生在 MySQL 客户端发送认证数据前。"""
    def wrap_socket(self,*args,**kwargs):
        if not getattr(self,"expected",None):
            raise ssl.SSLError("missing server pin")
        s=super().wrap_socket(*args,**kwargs)
        try:
            der=s.getpeercert(binary_form=True)
            if not der or not hmac.compare_digest(hashlib.sha256(der).hexdigest(),self.expected):
                raise ssl.SSLCertVerificationError("server identity does not match the trusted certificate")
            from cryptography import x509
            from datetime import datetime,timezone
            cert=x509.load_der_x509_certificate(der)
            if not cert.not_valid_before_utc <= datetime.now(timezone.utc) <= cert.not_valid_after_utc:
                raise ssl.SSLCertVerificationError("server certificate outside validity interval")
        except BaseException:
            s.close()
            raise
        return s

def tls_options(host, *, require_tls=False):
    ca=os.getenv("JR_DB_CA")
    cert=os.getenv("JR_DB_SERVER_CERT")
    pin=os.getenv("JR_DB_SHA256")
    if cert or pin:
        if ca:
            raise ValueError("请选择 CA 主机名验证或独立确认的证书指纹")
        ctx=PinnedContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.expected=pinned_value(cert,pin)
        # 此分支以独立获取的精确证书作为唯一信任锚。上面的校验不可选，失败即关闭连接。
        ctx.check_hostname=False
        if cert:
            ctx.load_verify_locations(cadata=Path(cert).read_text(encoding="ascii").rstrip(chr(0)).strip())
            ctx.verify_flags|=ssl.VERIFY_X509_PARTIAL_CHAIN
        else:
            # 仅有带外指纹时，wrap_socket 在返回任何连接给客户端前强制匹配叶证书。
            ctx.verify_mode=ssl.CERT_NONE
    elif host!="127.0.0.1" or ca or require_tls:
        ctx=ssl.create_default_context(cafile=ca or None)
    else:
        return {}
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    return {"ssl":ctx}
