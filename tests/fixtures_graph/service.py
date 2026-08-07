from helpers import external

def helper():
    """Return a value."""
    return 1

class Worker:
    def run(self):
        return helper() + self.local() + external()

    def local(self):
        return 2