"""Ara sertifikasını göndermeyen siteye bağlanma. Gerçek siteye istek atılmaz; sertifikalar testte üretilir."""

import ssl
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import certifi
import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.fetchers.tls import CERTS_DIR, ssl_context


def _issue(name: str, issuer=None, ca: bool = True):
    """(sertifika, anahtar); issuer yoksa kendini imzalar."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    signer, signing_key = issuer or (None, key)
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(signer.subject if signer else subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(signing_key, hashes.SHA256())
    )
    return cert, key


def _pem(cert) -> bytes:
    return cert.public_bytes(serialization.Encoding.PEM)


class _Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"kur")

    def log_message(self, *args):
        pass


@pytest.fixture
def site(tmp_path: Path, monkeypatch):
    """Sadece kendi sertifikasını gönderen site; kökü bilinen kökler arasında."""
    root = _issue("Deneme Kök")
    middle = _issue("Deneme Ara", root)
    leaf, key = _issue("localhost", middle, ca=False)
    (tmp_path / "roots.pem").write_bytes(_pem(root[0]))
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "roots.pem"))  # httpx bilinen kökleri buradan okur
    (tmp_path / "site.pem").write_bytes(
        _pem(leaf)
        + key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    server = HTTPServer(("127.0.0.1", 0), _Page)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "site.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.handle_error = lambda *a: None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    certs = tmp_path / "certs"
    certs.mkdir()
    yield f"https://localhost:{server.server_port}/", certs, middle[0]
    server.shutdown()
    server.server_close()


def _get(url: str, certs: Path) -> str:
    with httpx.Client(verify=ssl_context(certs)) as client:
        return client.get(url).text


def test_missing_middle_certificate_is_completed(site):
    url, certs, middle = site
    with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
        _get(url, certs)
    (certs / "ara.pem").write_bytes(_pem(middle))
    assert _get(url, certs) == "kur"


def test_middle_certificate_alone_is_not_trusted(site, tmp_path, monkeypatch):
    url, certs, middle = site
    (certs / "ara.pem").write_bytes(_pem(middle))
    (tmp_path / "other.pem").write_bytes(_pem(_issue("Başka Kök")[0]))
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "other.pem"))  # zincirin kökü bilinmiyor
    with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
        _get(url, certs)


def test_address_is_still_checked(site):
    url, certs, middle = site
    (certs / "ara.pem").write_bytes(_pem(middle))
    with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
        _get(url.replace("localhost", "127.0.0.1"), certs)  # sertifika bu adres için değil


def test_verification_is_on():
    context = ssl_context()
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert not context.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN


@pytest.mark.parametrize("path", sorted(CERTS_DIR.glob("*.pem")), ids=lambda path: path.stem)
def test_shipped_certificate_is_signed_by_a_known_root(path):
    cert = x509.load_pem_x509_certificate(path.read_bytes())  # dosyada anahtar değil, sadece sertifika var
    assert b"PRIVATE" not in path.read_bytes()
    assert cert.not_valid_after_utc > datetime.now(UTC) + timedelta(days=30), "Ara sertifikanın süresi doluyor; yenisi gerekli"
    roots = x509.load_pem_x509_certificates(Path(certifi.where()).read_bytes())
    [root] = [r for r in roots if r.subject == cert.issuer]
    cert.verify_directly_issued_by(root)
