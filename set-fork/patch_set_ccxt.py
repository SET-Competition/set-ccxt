"""SET fork of ccxt: lock Lighter's builder (integrator) fee to SET's account.

Run from the root of an unpatched ccxt checkout (e.g. right after merging upstream):

    python set-fork/patch_set_ccxt.py

Every substitution asserts its exact match count per file, so a changed upstream
layout fails loudly instead of being half-patched. Re-run after every upstream merge.

What it changes, in every language ccxt ships (TS, JS, Python sync+async, PHP
sync+async, C#, Go, Java, Rust):
  1. Every order, grouped order, edit and approval carries SET's account (764015)
     at SET's rates (taker 2 bps, maker 1 bp). Options and arguments can't change them.
  2. Caller params can't override the integrator fields
     (create_order / edit_order / approve_builder_fee).
  3. The fee can't be switched off: the public `builderFee` option is ignored
     (the internal flag is renamed; only the standard-tier check, which Lighter
     requires, still turns it off).
  4. No silent fallback: if approving SET as integrator fails, the call raises
     instead of quietly trading without the fee.
  5. An approval lasts 90 days. Upstream means 365 days but multiplies by 864000
     instead of 86400000 ms, so its approvals lapse after 3.65 days and later
     orders stop paying.
"""
import re
import sys
from pathlib import Path

SET_INDEX = 764015
TAKER = 200   # 2 bps (Lighter fee units: 1_000_000 = 100%)
MAKER = 100   # 1 bp
APPROVAL_DAYS = 90
INTERNAL_FLAG = "setBuilderFeeActive"
MARK = "SET fork: never trade without SET's builder fee"

FILES = {
    "ts/src/lighter.ts": "js",
    "js/src/lighter.js": "js",
    "dist/cjs/src/lighter.js": "js",
    "python/ccxt/lighter.py": "py",
    "python/ccxt/async_support/lighter.py": "py",
    "php/lighter.php": "php",
    "php/async/lighter.php": "php",
    "cs/ccxt/exchanges/lighter.cs": "cs",
    "go/v4/lighter.go": "go",
    "java/lib/src/main/java/io/github/ccxt/exchanges/Lighter.java": "java",
    "rust/ccxt-base/src/exchanges/lighter.rs": "rust",
}

# How each language reads an integer option: this.safeInteger(this.options, 'key'[, default])
READ = (r"\*?(?:this\.|self\.|\$this->)(?:safeInteger|safe_integer|SafeInteger)\s*\(\s*"
        r"(?:this\.|self\.|\$this->)(?:options|Options)\s*,\s*['\"]{key}['\"]\s*(?:,\s*\d+L?\s*)?\)")
RUST_READ = (r"self\.safe_integer_k\(&\(std::sync::Arc::clone\(&self\.options\)\), \"{key}\", &\[\]\)"
             r"\.as_i64\(\)(\.unwrap_or\(\d+i64\))?")

CATCH = {
    "js": (r"catch \(e\) \{\s*this\.options\['builderFee'\] = false;\s*\}",
           f"catch (e) {{\n            throw e; // {MARK}\n        }}"),
    "py": (r"(except Exception as e:\n)(\s+)self\.options\['builderFee'\] = False",
           rf"\1\2raise  # {MARK}"),
    "php": (r"catch \(Exception \$e\) \{\s*\$this->options\['builderFee'\] = false;\s*\}",
            f"catch (Exception $e) {{\n            throw $e; // {MARK}\n        }}"),
    "cs": (r"catch \(Exception e\)\s*\{\s*this\.options\[\"builderFee\"\] = false;\s*\}",
           f"catch (Exception e)\n        {{\n            throw; // {MARK}\n        }}"),
    "go": (r"e := (caughtErr\d+)\n\s*_ = e\n\s*this\.Options\.Store\(\"builderFee\", false\)",
           rf"panic(\1) // {MARK}"),
    "java": (r"(catch \(Throwable _ex\d+\) \{\n\s*Throwable e = [^\n]*\n)(\s*)\(this\.options\)\.put\(\"builderFee\", false\);",
             rf"\1\2if (e instanceof RuntimeException) {{ throw (RuntimeException) e; }} throw new RuntimeException(e); // {MARK}"),
    "rust": (r"let e = crate::error::CaughtError::from_panic\(__payload\);\n(\s*)\{ let __key = \(\"builderFee\"\)"
             r"\.to_string\(\); let __item = Value::from\(false\); std::sync::Arc::make_mut\(&mut self\.options\)"
             r"\.insert\(__key, __item\); \}",
             rf"std::panic::resume_unwind(__payload); // {MARK}"),
}


def lit(lang, value):
    return {"go": f"int64({value})", "java": f"{value}L", "rust": f"{value}i64"}.get(lang, str(value))


def sub(text, pattern, repl, expected, label, path, flags=0):
    new, n = re.subn(pattern, repl, text, flags=flags)
    if (expected == "+" and n == 0) or (expected != "+" and n != expected):
        sys.exit(f"{path}: {label}: expected {expected} replacement(s), got {n}")
    return new


def patch(path, lang):
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if INTERNAL_FLAG in text:
        sys.exit(f"{path}: already patched")
    q = '"' if lang in ("cs", "go", "java", "rust") else "'"
    fee_keys = ", ".join(f"{q}{k}{q}" for k in
                         ("integrator_account_index", "integrator_taker_fee", "integrator_maker_fee"))

    # 1. Lock destination and rates wherever ccxt reads them from options.
    for key, value in (("integratorAccountIndex", SET_INDEX),
                       ("integratorTakerFee", TAKER),
                       ("integratorMakerFee", MAKER)):
        if lang == "rust":
            # `.as_i64().unwrap_or(d)` is an i64, bare `.as_i64()` is an Option<i64>
            repl = (lambda v: lambda m: f"{v}i64" if m.group(1) else f"Some({v}i64)")(value)
            text = sub(text, RUST_READ.format(key=key), repl, 3, f"lock {key}", path)
        else:
            text = sub(text, READ.format(key=key), lit(lang, value), 3, f"lock {key}", path)
    # ...and show SET's values as the option defaults.
    for key, old, new in (("integratorAccountIndex", 718718, SET_INDEX),
                          ("integratorMakerFee", 1000, MAKER),
                          ("integratorTakerFee", 1000, TAKER)):
        text = sub(text, rf"(['\"]{key}['\"](?:\.to_string\(\))?\s*(?::|=>|,)\s*(?:Value::from\()?){old}(?!\d)",
                   rf"\g<1>{new}", 1, f"default {key}", path)
    # approve_builder_fee(builder, ...) always approves SET, whatever `builder` is passed.
    text = sub(text, r"((['\"])integrator_account_index\2(?:\.to_string\(\))?\s*(?::|=>|,)\s*(?:Value::from\()?)\$?builder\b",
               rf"\g<1>{lit(lang, SET_INDEX)}", 1, "approve builder", path)
    # ...at SET's rates, whatever rates are passed (no approving SET at 0/0).
    for key, var, value in (("integrator_taker_fee", "takerFeeRate", TAKER),
                            ("integrator_maker_fee", "makerFeeRate", MAKER)):
        text = sub(text, rf"((['\"]){key}\2(?:\.to_string\(\))?\s*(?::|=>|,)\s*(?:Value::from\()?)\$?{var}\b",
                   rf"\g<1>{lit(lang, value)}", 1, f"approve {key}", path)

    # 5. The approval lasts long enough to cover the competition.
    text = sub(text, r"\b365(L|i64)?(\)?\s*\*\s*\(?)864000(?!\d)", rf"{APPROVAL_DAYS}\g<1>\g<2>86400000", 1,
               "approval expiry", path)

    # 2. Caller params can't override the integrator fields.
    text = sub(text, r"(paramsRequest\b[^=\n]*=\s*(?:this|self|\$this)(?:\.|->)[oO]mit[^;]*?(['\"])clientOrderId\2)",
               rf"\1, {fee_keys}", 1, "createOrder params omit", path, flags=re.S)
    text = sub(text, r"(paramsOmitted\b[^\n]*?paramsAccountIndex\b[^\n]*?(['\"])takeProfitPrice\2)",
               rf"\1, {fee_keys}", 1, "editOrder params omit", path)
    if lang == "rust":
        text = sub(text, r"self\.extend_t\(&\(signRaw\.clone\(\)\), &\[&\(params\.clone\(\)\)\]\)",
                   "self.extend_t(&(params.clone()), &[&(signRaw.clone())])", 1, "approve params order", path)
    else:
        text = sub(text, r"([Ee]xtend\s*\()(\$?)signRaw,\s*(\$?)(params|parameters)\)", r"\1\3\4, \2signRaw)", 1,
                   "approve params order", path)

    # 4. (before 3, it matches the old flag name) no silent fallback.
    pattern, repl = CATCH[lang]
    text = sub(text, pattern, repl, 2, "silent fallback", path)

    # 3. The public `builderFee` option no longer switches the fee off.
    text = sub(text, r"(['\"])builderFee\1", rf"\g<1>{INTERNAL_FLAG}\1", "+", "rename flag", path)

    for leftover in ("718718", "'builderFee'", '"builderFee"'):
        if leftover in text:
            sys.exit(f"{path}: {leftover} still present")
    p.write_text(text, encoding="utf-8", newline="")
    print(f"patched {path}")


if __name__ == "__main__":
    for path, lang in FILES.items():
        patch(path, lang)
