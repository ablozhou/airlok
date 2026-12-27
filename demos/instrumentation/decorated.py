"""Compare an explicit decorator with the unchanged OrderService demo."""

from pathlib import Path
import airlok

ROOT = Path(__file__).resolve().parents[2]


@airlok.guard("orders.read")
def read(order_id):
    return {"order": order_id, "status": "open"}


def main():
    with airlok.instrument(ROOT / "config/instrumentation.toml"):
        print(read(1001))
        try:
            read(1002)
        except airlok.SecurityError as exc:
            if exc.code == "POLICY_DENIED":
                print("1002: denied before the function ran")
                return
            raise
        raise RuntimeError("Expected the second order to be denied")


if __name__ == "__main__":
    main()
