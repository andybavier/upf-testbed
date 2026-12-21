# poll_routes.py: run inside the bess container right after up4. Polls
# coreRoutes every 10 ms and prints, as Unix times, when the default route
# first leads to a next-hop gate (not 8191) and when all N routes are there.
import sys, time
sys.path.insert(0, "/opt/bess")
from pybess.bess import BESS

want = int(sys.argv[1])
b = BESS()
b.connect(grpc_url="localhost:10514")
start = time.time()
default_at = None
while time.time() - start < 120:
    try:
        r = b.run_module_command("coreRoutes", "dump", "EmptyArg", {})
        routes = list(r.routes)
    except Exception:
        time.sleep(0.01)
        continue
    d = [x for x in routes if x.prefix_len == 0]
    if default_at is None and d and d[0].gate != 8191:
        default_at = time.time()
        print("default %.3f gate %d (%d routes)" % (default_at, d[0].gate, len(routes)), flush=True)
    if len(routes) >= want:
        print("all %.3f (%d routes)" % (time.time(), len(routes)), flush=True)
        break
    time.sleep(0.01)
else:
    print("timeout: %d routes" % len(routes))
