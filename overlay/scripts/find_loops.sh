#!/bin/bash
# Find files a client downloads from the cache over and over again. That is what
# a corrupt cache entry looks like (download stuck at 99%). Prints the matching
# purge_url.sh command for each of them.
#
# Usage: find_loops.sh [repeats] [log lines]
#   repeats     report from this many identical requests by one client (default 10)
#   log lines   how much of the end of access.log to read (default 500000)
set -euo pipefail

REPEATS=${1:-10}
LINES_TO_READ=${2:-500000}
ACCESS_LOG=${ACCESS_LOG:-/data/logs/access.log}

if tail -n 1 "$ACCESS_LOG" | grep -q '^{'; then
	echo "Only NGINX_LOG_FORMAT=cachelog is supported" >&2
	exit 2
fi

# Fields split at quotes: 1 = "[identifier] client ...", 2 = request, 8 = cache status, 12 = range
tail -n "$LINES_TO_READ" "$ACCESS_LOG" | awk -F'"' -v repeats="$REPEATS" '
	$8 == "HIT" {
		split($1, head, " "); split($2, request, " ")
		identifier = substr(head[1], 2, length(head[1]) - 2)
		path = request[2]; sub(/\?.*/, "", path)
		count[identifier " " path " " head[2] " " $12]++
	}
	END {
		for (key in count) if (count[key] >= repeats) {
			split(key, part, " ")
			printf "%d x by %s: /scripts/purge_url.sh %s \"%s\"\n", count[key], part[3], part[1], part[2]
			found = 1
		}
		if (!found) print "No client requested the same cached file " repeats " times or more"
	}' | sort -rn
