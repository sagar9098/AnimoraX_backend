import argparse
import json
import statistics
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

PATHS = (
    "/api/v1/health/",
    "/api/v1/health/ready/",
    "/api/v1/products/?page=1",
    "/api/v1/catalogue/categories/tree/",
    "/api/v1/storefront/homepage-sections/",
)


def request_once(url, forwarded_https=False):
    started = time.perf_counter()
    request = urllib.request.Request(
        url,
        headers={"X-Forwarded-Proto": "https"} if forwarded_https else {},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        status = error.code
    except OSError:
        status = 0
    return status, (time.perf_counter() - started) * 1000


def percentile(values, percentile_value):
    ordered = sorted(values)
    index = min(
        len(ordered) - 1,
        max(0, round((percentile_value / 100) * (len(ordered) - 1))),
    )
    return ordered[index]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--max-error-rate", type=float, default=0.01)
    parser.add_argument("--max-p95-ms", type=float, default=1000)
    parser.add_argument("--forwarded-https", action="store_true")
    args = parser.parse_args()
    urls = [
        f"{args.host.rstrip('/')}{PATHS[index % len(PATHS)]}"
        for index in range(args.requests)
    ]
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        futures = [
            executor.submit(request_once, url, args.forwarded_https) for url in urls
        ]
        results = [future.result() for future in as_completed(futures)]
    duration = time.perf_counter() - started
    latencies = [latency for _, latency in results]
    errors = sum(not 200 <= status < 400 for status, _ in results)
    report = {
        "requests": len(results),
        "concurrency": args.concurrency,
        "duration_seconds": round(duration, 3),
        "requests_per_second": round(len(results) / duration, 2),
        "errors": errors,
        "error_rate": round(errors / len(results), 4),
        "latency_ms": {
            "mean": round(statistics.fmean(latencies), 2),
            "p50": round(percentile(latencies, 50), 2),
            "p95": round(percentile(latencies, 95), 2),
            "p99": round(percentile(latencies, 99), 2),
        },
    }
    print(json.dumps(report, indent=2))
    if (
        report["error_rate"] > args.max_error_rate
        or report["latency_ms"]["p95"] > args.max_p95_ms
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
