from collections import OrderedDict
from concurrent.futures import Future
from threading import Lock
from time import monotonic


class ReadCache:
    """Bounded lookup cache owned by one Geniffy credential/space adapter."""

    def __init__(self, capacity=192, clock=monotonic):
        self.capacity = capacity
        self.clock = clock
        self.lock = Lock()
        self.values = OrderedDict()
        self.pending = {}

    def get(self, key, ttl, load):
        with self.lock:
            if key in self.values:
                expiry, value = self.values[key]
                if ttl and expiry > self.clock():
                    self.values.move_to_end(key)
                    return value
                del self.values[key]
            flight = self.pending.get(key)
            leader = flight is None
            if leader:
                flight = self.pending[key] = Future()
        if not leader:
            return flight.result()
        try:
            value = load()
            with self.lock:
                if self.pending.get(key) is flight:
                    if ttl:
                        self.values[key] = (self.clock() + ttl, value)
                        while len(self.values) > self.capacity:
                            self.values.popitem(last=False)
                    del self.pending[key]
            flight.set_result(value)
            return value
        except BaseException as error:
            with self.lock:
                if self.pending.get(key) is flight:
                    del self.pending[key]
            flight.set_exception(error)
            raise

    def invalidate(self, matches):
        with self.lock:
            for key in set(self.values) | set(self.pending):
                if matches(key):
                    self.values.pop(key, None)
                    self.pending.pop(key, None)
