import os
import time
import uuid
import random
import threading
import requests


# ---- Configuration ----
TARGETS = [t.strip() for t in os.getenv("TARGETS", "").splitlines() if t.strip()]
RATE = float(os.getenv("RATE", "4"))  # requests per second overall


def headers():
    return {"X-Trace-Id": str(uuid.uuid4())}


# ---- Worker Function ----
def worker(url: str):
    while True:
        try:
            if "login" in url:
                requests.post(url, headers=headers(), timeout=2)
            elif "charge" in url:
                requests.post(url, headers=headers(), timeout=3)
            else:
                # /stock randomly picks an item
                item = random.choice(["widget", "gadget", "sprocket"])
                requests.get(url, params={"item": item}, headers=headers(), timeout=2)

        except Exception:
            # Ignore transient connection errors
            pass
        finally:
            time.sleep(1.0 / max(RATE, 1))


# ---- Entry Point ----
if __name__ == "__main__":
    print("Traffic targets:", TARGETS)

    threads = []
    for tgt in TARGETS:
        t = threading.Thread(target=worker, args=(tgt,), daemon=True)
        t.start()
        threads.append(t)

    # Keep alive forever
    while True:
        time.sleep(10)
