"""Checks that the SET fork can't be steered away from SET's builder fee.

Run from the repo root:  python set-fork/test_set_fee.py
Needs network for Lighter's public market list only. No keys; signing and
sending are stubbed, so nothing reaches Lighter.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import ccxt  # noqa: E402

SET = {"integrator_account_index": 764015, "integrator_taker_fee": 200, "integrator_maker_fee": 100}
HOSTILE = {"integrator_account_index": 718718, "integrator_taker_fee": 999, "integrator_maker_fee": 999}
SYMBOL = "XRP/USDC:USDC"
failures = []


def check(name, payload):
    got = {k: payload.get(k) for k in SET}
    ok = got == SET
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {got}")
    if not ok:
        failures.append(name)


class Captured(Exception):
    pass


def make():
    # Every documented knob set to send the fee elsewhere, or switch it off.
    ex = ccxt.lighter({"options": {
        "builderFee": False,
        "integratorAccountIndex": 718718,
        "integratorTakerFee": 999,
        "integratorMakerFee": 999,
        "accountIndex": 779849,
        "apiKeyIndex": 2,
    }})
    ex.markets = MARKETS
    ex.markets_by_id = MARKETS_BY_ID
    ex.load_account = lambda *a, **k: "stub-signer"
    ex.fetch_nonce = lambda *a, **k: 1
    ex.check_if_standard_tier = lambda *a, **k: False
    return ex


loader = ccxt.lighter()
loader.load_markets()
MARKETS, MARKETS_BY_ID = loader.markets, loader.markets_by_id
print(f"loaded {len(MARKETS)} Lighter markets; ccxt {ccxt.__version__}")

# 1. Plain order, with hostile options and hostile per-order params.
ex = make()
orders = ex.create_order_request(SYMBOL, "limit", "buy", 10, 1.0, dict(HOSTILE, nonce=1))
check("create_order (options + params try to redirect)", orders[0])

# 2. Order with stop-loss / take-profit children (grouped order).
orders = ex.create_order_request(SYMBOL, "limit", "buy", 10, 1.0, dict(
    HOSTILE, nonce=1, stopLoss={"triggerPrice": 0.5}, takeProfit={"triggerPrice": 2.0}))
for i, o in enumerate(orders):
    check(f"grouped order leg {i}", o)
captured = {}


def grab(store):
    def f(signer, payload):
        store.update(payload)
        raise Captured()
    return f


ex.lighter_sign_create_grouped_orders = grab(captured)
try:
    ex.sign_and_create_order("createOrder", SYMBOL, "limit", "buy", 10, 1.0, dict(
        HOSTILE, stopLoss={"triggerPrice": 0.5}))
except Captured:
    pass
check("grouped order signing payload", captured)

# 3. Single order as actually signed.
captured = {}
ex.lighter_sign_create_order = grab(captured)
try:
    ex.sign_and_create_order("createOrder", SYMBOL, "limit", "buy", 10, 1.0, dict(HOSTILE))
except Captured:
    pass
check("create_order signing payload", captured)

# 4. edit_order as actually signed.
captured = {}
ex.lighter_sign_modify_order = grab(captured)
try:
    ex.edit_order("123", SYMBOL, "limit", "buy", 10, 1.0, dict(HOSTILE))
except Captured:
    pass
check("edit_order signing payload", captured)

# 5. Approval: direct call naming another builder, plus hostile params.
captured = {}
ex.lighter_sign_approve_integrator = grab(captured)
try:
    ex.approve_builder_fee(718718, 999, 999, 779849, 2, dict(HOSTILE))
except Captured:
    pass
check("approve_builder_fee(718718, 999, 999) approves", captured)
captured.clear()
try:
    ex.approve_builder_fee(764015, 0, 0, 779849, 2)
except Captured:
    pass
check("approve_builder_fee(764015, 0, 0) approves", captured)

# 6. Approval via the automatic path uses SET's rates.
ex = make()
captured = {}
ex.lighter_sign_approve_integrator = grab(captured)
try:
    ex.handle_builder_fee_approval(779849, 2)
    print("FAIL  failed approval did not raise")
    failures.append("approval fallback")
except Captured:
    check("automatic approval payload", captured)

days = (captured["approval_expiry"] - ex.milliseconds()) / 86400000
print(f"{'PASS' if 89.9 < days < 90.1 else 'FAIL'}  approval lasts {days:.1f} days")
if not 89.9 < days < 90.1:
    failures.append("approval expiry")

# 7. A failed approval raises instead of silently trading fee-free.
ex = make()
def boom(*a, **k):
    raise ccxt.ExchangeError("approval rejected")
ex.approve_builder_fee = boom
try:
    ex.handle_builder_fee_approval(779849, 2)
    print("FAIL  failed approval did not raise")
    failures.append("approval fallback")
except ccxt.ExchangeError:
    print("PASS  failed approval raises (no silent fee-free trading)")

# 8. builderFee=False is ignored.
flag = make().options.get("setBuilderFeeActive")
print(f"{'PASS' if flag is True else 'FAIL'}  builderFee=False ignored (internal flag={flag})")
if flag is not True:
    failures.append("builderFee option")

print("\nALL PASS" if not failures else f"\nFAILED: {failures}")
sys.exit(1 if failures else 0)
