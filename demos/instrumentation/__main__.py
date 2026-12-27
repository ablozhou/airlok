import sys

from .orders import OrderService

print(OrderService().read(sys.argv[1] if len(sys.argv) > 1 else "1001"))
