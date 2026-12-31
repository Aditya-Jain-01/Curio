import logging
import signal
from time import sleep

from backend.business_logic import enrichment
from backend.data_access import database


class _StopSignal:
    def __init__(self):
        self._stopped = False

    def stop(self, signum, frame):
        self._stopped = True

    def is_set(self):
        return self._stopped

    def wait(self, timeout):
        if not self._stopped:
            sleep(timeout)


def main():
    """Run the staged and legacy enrichment queues in a dedicated process."""
    stop = _StopSignal()
    signal.signal(signal.SIGINT, stop.stop)
    signal.signal(signal.SIGTERM, stop.stop)
    database.init_pool()
    try:
        enrichment.run(stop)
    finally:
        database.close_pool()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    main()
