"""The installation's certificate authority.

To put a secret into a request the egress proxy must read the request, so for a host a secret is bound to it
answers with a certificate of this authority in place of the host's own. A sandbox trusts it because the
authority's certificate is in the bundle every sandbox is given. Its certificates carry every identifier a strict
verifier asks for (key identifiers, key usage): recent TLS clients refuse anything less.
"""

import datetime
import ipaddress
import ssl
import tempfile
from collections import OrderedDict
from pathlib import Path

import certifi
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

_AUTHORITY_DAYS = 3650
HOST_LASTS = datetime.timedelta(hours=24)              # how long the certificate shown for a host is good
# How long before its end another is made in its place: at half its life, so the other half is left for a clock that
# jumps, or a machine that stops.
RENEWED_BEFORE = HOST_LASTS / 2
HOSTS_KEPT = 4096                                      # the most hosts kept: past it, the longest unasked for goes
_NAME = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "HarnessGateway"),
                   x509.NameAttribute(NameOID.COMMON_NAME, "HarnessGateway egress authority")])


def now() -> datetime.datetime:
    """The wall clock. A certificate's life is counted by it, so everything decided about a certificate is too: never
    by the monotonic clock, which stops while a machine sleeps."""
    return datetime.datetime.now(datetime.UTC)


def _pem(key: ec.EllipticCurvePrivateKey) -> str:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption()).decode()


def _certificate(subject: x509.Name, public: ec.EllipticCurvePublicKey, lasts: datetime.timedelta,
                 *, authority: bool) -> x509.CertificateBuilder:
    """What both kinds of certificate share: who it is for, how long, and what its key may do."""
    began = now()
    return (x509.CertificateBuilder().subject_name(subject).public_key(public)
            .serial_number(x509.random_serial_number())
            .not_valid_before(began - datetime.timedelta(minutes=5))        # clocks disagree a little
            .not_valid_after(began + lasts)
            .add_extension(x509.BasicConstraints(ca=authority, path_length=0 if authority else None), critical=True)
            .add_extension(x509.KeyUsage(
                digital_signature=True, key_cert_sign=authority, crl_sign=authority, content_commitment=False,
                key_encipherment=False, data_encipherment=False, key_agreement=False, encipher_only=False,
                decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), critical=False))


def new_authority() -> tuple[str, str]:
    """A new authority: its certificate and its private key, both as PEM."""
    key = ec.generate_private_key(ec.SECP256R1())
    certificate = (_certificate(_NAME, key.public_key(), datetime.timedelta(days=_AUTHORITY_DAYS), authority=True)
                   .issuer_name(_NAME).sign(key, hashes.SHA256()))
    return certificate.public_bytes(serialization.Encoding.PEM).decode(), _pem(key)


def trust_bundle(authority_certificate: str) -> str:
    """What a sandbox trusts: the public roots, and the installation's own authority."""
    return f"{certifi.contents().rstrip()}\n\n# HarnessGateway egress authority\n{authority_certificate.strip()}\n"


class Authority:
    """Makes, on demand, the TLS identity the proxy shows a sandbox in place of a host's own."""

    def __init__(self, certificate_pem: str, key_pem: str) -> None:
        self._certificate = x509.load_pem_x509_certificate(certificate_pem.encode())
        key = serialization.load_pem_private_key(key_pem.encode(), password=None)
        assert isinstance(key, ec.EllipticCurvePrivateKey)
        self._key = key
        self._host_key = ec.generate_private_key(ec.SECP256R1())       # one key serves every host's certificate
        # By host, the one asked for longest ago first: until when what was made for it is shown (by the wall clock),
        # and it.
        self._contexts: OrderedDict[str, tuple[datetime.datetime, ssl.SSLContext]] = OrderedDict()

    @property
    def kept(self) -> int:
        """How many hosts what was made is kept for now."""
        return len(self._contexts)

    def context_for(self, host: str) -> ssl.SSLContext:
        """A server-side TLS context that proves to be `host`, to whoever trusts this authority."""
        kept = self._contexts.get(host)
        if kept and kept[0] > now():
            self._contexts.move_to_end(host)                    # asked for now: the last to be forgotten
            return kept[1]
        try:
            name: x509.GeneralName = x509.IPAddress(ipaddress.ip_address(host))
        except ValueError:
            name = x509.DNSName(host)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host[:64])])
        certificate = (
            _certificate(subject, self._host_key.public_key(), HOST_LASTS, authority=False)
            .issuer_name(self._certificate.subject)
            .add_extension(x509.SubjectAlternativeName([name]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self._key.public_key()), critical=False)
            .sign(self._key, hashes.SHA256()))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        with tempfile.TemporaryDirectory(prefix="hg-proxy-") as folder:     # the ssl module reads an identity
            chain, key = Path(folder, "chain.pem"), Path(folder, "key.pem")  # from files only
            chain.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
            key.touch(mode=0o600)
            key.write_text(_pem(self._host_key))
            context.load_cert_chain(str(chain), str(key))
        context.set_alpn_protocols(["http/1.1"])                # what the proxy reads is HTTP/1.1
        self._contexts[host] = (certificate.not_valid_after_utc - RENEWED_BEFORE, context)
        self._contexts.move_to_end(host)
        while len(self._contexts) > HOSTS_KEPT:
            self._contexts.popitem(last=False)
        return context
