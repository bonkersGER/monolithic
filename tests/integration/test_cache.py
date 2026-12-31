"""Behaviour tests for the cache, run against a started cache and cdn.py.

Environment: CACHE=<ip:port of the cache>  CDN=<ip:port of cdn.py>
Usage: test_cache.py [test name ...]      Exit code = number of failed tests
"""
import http.client, json, os, sys, time, traceback
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote
from cdn import content

RUN = str(int(time.time()))        # unique paths, so the tests can be repeated on a filled cache
POOL = ThreadPoolExecutor(64)
MB = 1048576


def get(path, host="a.test"):
    conn = http.client.HTTPConnection(os.environ["CACHE"], timeout=100)
    conn.request("GET", path, headers={"Host": host})
    r = conn.getresponse()
    try:
        r.body, r.complete = r.read(), True
    except http.client.IncompleteRead as e:
        r.body, r.complete = e.partial, False
    conn.close()
    r.cache = r.headers.get("X-Upstream-Cache-Status")
    return r


def cdn_log(path):
    conn = http.client.HTTPConnection(os.environ["CDN"], timeout=10)
    conn.request("GET", "/_log?path=" + path)
    return json.loads(conn.getresponse().read())


def expect(ok, message):
    if not ok:
        raise AssertionError(message)


def expect_file(r, path, size):
    expect(r.status == 200, f"status {r.status}, expected 200")
    expect(r.complete and r.body == content(size, path), f"wrong or incomplete content ({len(r.body)} of {size} bytes)")


def test_plain_file_is_cached():
    path, size = f"/{RUN}/plain", 2500000
    first, second = get(f"{path}?size={size}"), get(f"{path}?size={size}")
    expect_file(first, path, size)
    expect_file(second, path, size)
    expect((first.cache, second.cache) == ("MISS", "HIT"), f"cache status {first.cache}, {second.cache}")
    expect(len(cdn_log(path)) == 3, f"{len(cdn_log(path))} CDN requests, expected 3 slices")


def redirect(name, status, target, path, size):
    expect_file(get(f"/{RUN}/{name}-start?redir={status}&to={quote(target, safe='')}"), path, size)


def test_redirect_sends_host_of_target():
    path = f"/{RUN}/other-host"
    redirect("other-host", 302, f"http://b.test{path}?size=2500000&need=b.test", path, 2500000)


def test_redirect_to_https_sends_sni():
    path = f"/{RUN}/tls"
    redirect("tls", 302, f"https://s.test{path}?size=2000", path, 2000)


def test_redirect_relative():
    path = f"/{RUN}/relative"
    redirect("relative", 302, f"{path}?size=2000", path, 2000)


def test_redirect_303_and_308():
    for status in (303, 308):
        path = f"/{RUN}/status-{status}"
        redirect(f"status-{status}", status, f"http://b.test{path}?size=2000", path, 2000)


def test_redirect_chain():
    path = f"/{RUN}/chain"
    second = f"http://b.test/{RUN}/chain-2?redir=302&to=" + quote(f"{path}?size=2500000&need=b.test", safe="")
    redirect("chain", 302, second, path, 2500000)


def test_redirect_loop_ends():
    path = f"/{RUN}/loop"
    get(f"{path}?loop=1")
    expect(len(cdn_log(path)) <= 12, f"{len(cdn_log(path))} CDN requests for one looping request")


def test_set_cookie_is_cached_and_hidden():
    path = f"/{RUN}/cookie"
    get(f"{path}?size=2000&cookie=1")
    r = get(f"{path}?size=2000&cookie=1")
    expect(r.cache == "HIT", f"second request was {r.cache}")
    expect("Set-Cookie" not in r.headers, "Set-Cookie was passed to the client")


def test_aborted_transfer_is_not_cached():
    path = f"/{RUN}/abort"
    get(f"{path}?size=200000&abort=1&norange=1")
    time.sleep(1)
    expect_file(get(f"{path}?size=200000&abort=1&norange=1"), path, 200000)


def test_broken_node_is_skipped():
    # The second slice gets a 503 from one of the two addresses of two.test
    bad = os.environ["CDN"].split(":")[0]
    for i in range(6):
        path = f"/{RUN}/broken-{i}"
        expect_file(get(f"{path}?size=2500000&bad={bad}&from={MB}", "two.test"), path, 2500000)


def test_hanging_node_is_skipped():
    # nginx picks the first address at random, 16 requests practically always hit the hanging one
    bad = os.environ["CDN"].split(":")[0]
    paths = [f"/{RUN}/hang-{i}" for i in range(16)]
    start = time.time()
    for path, r in zip(paths, POOL.map(lambda p: get(f"{p}?size=2000&hang=60&node={bad}", "two.test"), paths)):
        expect_file(r, path, 2000)
    took = time.time() - start
    expect(took > 10, "no request reached the hanging node")
    expect(took < 25, f"took {took:.0f} s")


def test_pause_in_transfer_is_tolerated():
    path = f"/{RUN}/pause"
    expect_file(get(f"{path}?size={MB}&pause=8"), path, MB)


def test_slow_slice_is_downloaded_once():
    path = f"/{RUN}/slow"
    for r in POOL.map(lambda _: get(f"{path}?size={MB}&rate=55000"), range(5)):
        expect_file(r, path, MB)
    expect(len(cdn_log(path)) == 1, f"slice was downloaded {len(cdn_log(path))} times")


def test_steam_server_status_is_proxied():
    before = len(cdn_log("/server-status"))
    r = get("/server-status")
    expect(r.status == 200 and len(cdn_log("/server-status")) == before + 1, f"status {r.status}, not answered by the CDN")


if __name__ == "__main__":
    tests = {n[5:]: f for n, f in list(globals().items()) if n.startswith("test_")}
    selected = sys.argv[1:] or list(tests)

    def run(name):
        try:
            tests[name]()
            return "PASS", ""
        except AssertionError as e:
            return "FAIL", f"  ({e})"
        except Exception:
            return "FAIL", "  " + traceback.format_exc(limit=1).splitlines()[-1]

    with ThreadPoolExecutor(32) as pool:
        results = list(zip(selected, pool.map(run, selected)))
    for name, (state, detail) in results:
        print(state, name + detail)
    failed = sum(state == "FAIL" for _, (state, _) in results)
    print(f"{len(results) - failed} passed, {failed} failed")
    sys.exit(failed)
