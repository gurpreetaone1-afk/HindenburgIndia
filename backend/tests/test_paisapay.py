"""PaisaPay: AES-256-ECB payload round trip (PHP openssl compatible) and the
rule that decides whether a status answer may credit a deposit."""
from decimal import Decimal

from app.services import paisapay_service as pp

SECRET = "0123456789abcdef0123456789abcdef"  # 32 chars = AES-256 key, like the merchant secret


def test_encrypt_decrypt_round_trip_and_form_spaces():
    data = {"amount": "300.00", "mobile": "9876543210", "client_txn_id": "HB1"}
    enc = pp.encrypt(data, SECRET)
    assert pp.decrypt(enc, SECRET) == data
    # A form post can turn "+" into " " — their PHP sample puts it back.
    assert pp.decrypt(enc.replace("+", " "), SECRET) == data


def test_decrypt_with_wrong_secret_fails():
    enc = pp.encrypt({"client_txn_id": "HB1"}, SECRET)
    try:
        pp.decrypt(enc, "f" * 32)
    except Exception:
        return
    raise AssertionError("wrong secret must not decrypt")


def test_paid_problem():
    want = Decimal("500")
    assert pp.paid_problem({"status": "SUCCESS", "amount": 500}, want=want) is None
    assert pp.paid_problem({"status": "success", "amount": "500.00"}, want=want) is None
    assert pp.paid_problem({"status": "PENDING", "amount": 500}, want=want) == "status PENDING"
    assert pp.paid_problem({"status": "FAILED", "amount": 500}, want=want) == "status FAILED"
    assert pp.paid_problem({"status": "SUCCESS", "amount": 300}, want=want) == "paid less than the deposit"
    assert pp.paid_problem({"status": "SUCCESS", "amount": "x"}, want=want) == "bad amount"


def test_amount_limits():
    for bad in (Decimal("299.99"), Decimal("100000.01")):
        try:
            pp.check_amount(bad)
        except pp.PaisaPayError:
            continue
        raise AssertionError(bad)
    pp.check_amount(Decimal("300"))
