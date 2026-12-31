#!/bin/bash
# Warn when CACHE_INDEX_SIZE is too small for CACHE_DISK_SIZE. nginx needs index
# memory for every cached slice. When it runs out, nginx deletes old content even
# though the disk still has plenty of space. This check never stops the start.

to_mb() {
	local value=${1,,}
	[[ "$value" =~ ^([0-9]+)([kmg]?)$ ]] || return 1
	case "${BASH_REMATCH[2]}" in
		g) echo $((BASH_REMATCH[1] * 1024)) ;;
		m) echo "${BASH_REMATCH[1]}" ;;
		k) echo $((BASH_REMATCH[1] / 1024)) ;;
		*) echo $((BASH_REMATCH[1] / 1048576)) ;;
	esac
}

INDEX_MB=$(to_mb "${CACHE_MEM_SIZE:-$CACHE_INDEX_SIZE}") || exit 0
DISK_MB=$(to_mb "$CACHE_DISK_SIZE") || exit 0

# 250m of index per 1000g of cache, as recommended by lancache.net
NEEDED_MB=$((DISK_MB / 1024 / 4))

if [[ "$INDEX_MB" -lt "$NEEDED_MB" ]]; then
	echo "WARNING: CACHE_INDEX_SIZE=${CACHE_MEM_SIZE:-$CACHE_INDEX_SIZE} is too small for CACHE_DISK_SIZE=${CACHE_DISK_SIZE}"
	echo "WARNING: Old content will be deleted before the disk is full. Set CACHE_INDEX_SIZE to at least ${NEEDED_MB}m"
fi
