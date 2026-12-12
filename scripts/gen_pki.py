"""Local PKI for TLS: a private root CA and a server certificate (ECDSA P-256).

    python scripts/gen_pki.py            -> data/pki/{ca.crt, ca.key, server.crt, server.key}

To remove the browser warning, trust the CA for the current Windows user:
    certutil -user -addstore Root data\\pki\\ca.crt
In production the server certificate would be issued by the operator's enterprise PKI and the
CA key kept offline (HSM).
"""
import datetime as dt
import ipaddress
import os
import socket
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

OUT = Path(__file__).resolve().parent.parent / "data" / "pki"


def write_key(key, path: Path) -> None:
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COUNTRY_NAME, "MA"),
                         x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Station Eau - PKI interne (prototype)"),
                         x509.NameAttribute(NameOID.COMMON_NAME, "SCADA-BioAuth Root CA")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now)
          .not_valid_after(now + dt.timedelta(days=1825))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False, key_encipherment=False,
                                       data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                       crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))

    srv_key = ec.generate_private_key(ec.SECP256R1())
    host = socket.gethostname()
    sans = [x509.DNSName("localhost"), x509.DNSName(host), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    srv = (x509.CertificateBuilder()
           .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "scada-bioauth.local")]))
           .issuer_name(ca_name).public_key(srv_key.public_key()).serial_number(x509.random_serial_number())
           .not_valid_before(now).not_valid_after(now + dt.timedelta(days=397))
           .add_extension(x509.SubjectAlternativeName(sans), critical=False)
           .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
           .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
           .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
           .sign(ca_key, hashes.SHA256()))

    write_key(ca_key, OUT / "ca.key")
    write_key(srv_key, OUT / "server.key")
    (OUT / "ca.crt").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (OUT / "server.crt").write_bytes(srv.public_bytes(serialization.Encoding.PEM))
    print(f"PKI générée dans {OUT}\n  CA     : {ca.subject.rfc4514_string()}\n  Serveur: SAN = localhost, {host}, 127.0.0.1")
    print("Faire confiance à la CA (Windows, utilisateur courant) :\n  certutil -user -addstore Root data\\pki\\ca.crt")


if __name__ == "__main__":
    main()
