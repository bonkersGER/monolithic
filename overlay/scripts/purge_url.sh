#!/bin/bash
# Remove one file (all of its slices) from the cache, so the next request
# downloads it again. Nothing else is touched and no restart is needed.
#
# Usage: purge_url.sh [-n] <cache identifier> <path>
#   -n                 only list the cache files, do not delete
#   cache identifier   first field in access.log, e.g. steam
#   path               request path from access.log, e.g. /depot/123/chunk/abc
set -euo pipefail

DRYRUN=false
if [[ "${1:-}" == "-n" ]]; then
	DRYRUN=true
	shift
fi
if [[ $# -ne 2 || "$2" != /* ]]; then
	sed -n '2,9s/^# \{0,1\}//p' "$0"
	exit 2
fi

IDENTIFIER=$1
# The cache key uses the decoded path without the query string
URLPATH=${2%%\?*}
if [[ "$URLPATH" == *%* ]]; then
	URLPATH=$(printf '%b' "${URLPATH//%/\\x}")
fi

CACHE_DIR=${CACHE_DIR:-/data/cache/cache}
SLICE=${CACHE_SLICE_SIZE:-1m}
case "${SLICE,,}" in
	*g) SLICE=$((${SLICE%[gG]} * 1073741824)) ;;
	*m) SLICE=$((${SLICE%[mM]} * 1048576)) ;;
	*k) SLICE=$((${SLICE%[kK]} * 1024)) ;;
esac

FOUND=0
MISSES=0
START=0
TOTAL=0
# Slices can be missing in between, so only stop behind the end of the file
# or, when its size is unknown, after 64 slices in a row were not cached
while [[ "$START" -lt "$TOTAL" || "$MISSES" -lt 64 ]]; do
	HASH=$(printf '%s' "${IDENTIFIER}${URLPATH}bytes=${START}-$((START + SLICE - 1))" | md5sum | cut -c1-32)
	FILE="${CACHE_DIR}/${HASH:30:2}/${HASH:28:2}/${HASH}"
	if [[ -f "$FILE" ]]; then
		if [[ "$TOTAL" -eq 0 ]]; then
			TOTAL=$(head -c 16384 "$FILE" | grep -a -i -m1 -o '^content-range: bytes [0-9]*-[0-9]*/[0-9]*' | sed 's#.*/##' || true)
			TOTAL=${TOTAL:-0}
		fi
		echo "$FILE"
		[[ "$DRYRUN" == "true" ]] || rm -f "$FILE"
		FOUND=$((FOUND + 1))
		MISSES=0
	else
		MISSES=$((MISSES + 1))
	fi
	START=$((START + SLICE))
	[[ "$TOTAL" -eq 0 || "$START" -lt "$TOTAL" ]] || break
done

if [[ "$FOUND" -eq 0 ]]; then
	echo "Nothing cached for ${IDENTIFIER} ${URLPATH}"
	exit 1
fi
if [[ "$DRYRUN" == "true" ]]; then
	echo "${FOUND} cache file(s) found, nothing deleted"
else
	echo "${FOUND} cache file(s) deleted"
fi
