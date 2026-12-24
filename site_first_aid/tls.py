"""Secure connections that also work where Python ships without a list of authorities."""
import os
import ssl

SYSTEM_LISTS = ("/etc/ssl/cert.pem", "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt")


def trusting():
    """A normal, strict context. Python from python.org on a Mac has no list, so use the system's."""
    ctx = ssl.create_default_context()
    default = ssl.get_default_verify_paths()
    if not ctx.cert_store_stats()["x509_ca"] and not (default.cafile or default.capath):
        for path in filter(os.path.isfile, SYSTEM_LISTS):
            ctx.load_verify_locations(path)
            break
    # Newer Python versions refuse some certificates that browsers accept.
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    return ctx


def unchecked():
    """For looking at a page behind a bad certificate. The certificate is reported separately."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    return ctx
