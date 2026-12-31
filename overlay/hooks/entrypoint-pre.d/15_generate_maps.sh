#!/bin/bash

IFS=' '
mkdir -p /data/cachedomains
echo "Bootstrapping Monolithic from ${CACHE_DOMAINS_REPO}"

export GIT_SSH_COMMAND="ssh -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no"
# Do not block the start for minutes when the git server is unreachable or crawling
export GIT_HTTP_LOW_SPEED_LIMIT=1000
export GIT_HTTP_LOW_SPEED_TIME=30
# git refuses to work in a directory owned by another user ("dubious ownership"),
# which happens with bind mounts and after the permissions repair in 20_perms_check.sh
git config --global --replace-all safe.directory /data/cachedomains
cd /data/cachedomains
if [[ ! -d .git ]]; then
	timeout 120 git clone --depth=1 --single-branch ${CACHE_DOMAINS_REPO} .
fi

if [[ "${NOFETCH:-false}" != "true" ]]; then
	# Disable error checking whilst we attempt to get latest
	set +e
	git remote set-url origin ${CACHE_DOMAINS_REPO}
	timeout 60 git fetch origin || echo "Failed to update from remote, using local copy of cache_domains"
	git reset --hard origin/${CACHE_DOMAINS_BRANCH}
	# Reenable error checking
	set -e
fi

TEMP_PATH=$(mktemp -d)
OUTPUTFILE=${TEMP_PATH}/outfile.conf
echo "map \"\$http_user_agent£££\$http_host\" \$cacheidentifier {" >> $OUTPUTFILE
echo "    default \$http_host;" >> $OUTPUTFILE
echo "    ~Valve\\/Steam\\ HTTP\\ Client\\ 1\.0£££.* steam;" >> $OUTPUTFILE
#Next line probably no longer needed as we are now regexing to victory
#echo "    hostnames;" >> $OUTPUTFILE
jq -r '.cache_domains | to_entries[] | .key' cache_domains.json | while read CACHE_ENTRY; do 
	#for each cache entry, find the cache indentifier
	CACHE_IDENTIFIER=$(jq -r ".cache_domains[$CACHE_ENTRY].name" cache_domains.json)
	jq -r ".cache_domains[$CACHE_ENTRY].domain_files | to_entries[] | .key" cache_domains.json | while read CACHEHOSTS_FILEID; do
		#Get the key for each domain files
		jq -r ".cache_domains[$CACHE_ENTRY].domain_files[$CACHEHOSTS_FILEID]" cache_domains.json | while read CACHEHOSTS_FILENAME; do
			#Get the actual file name
			echo Reading cache ${CACHE_IDENTIFIER} from ${CACHEHOSTS_FILENAME}
			cat ${CACHEHOSTS_FILENAME} | while read CACHE_HOST || [[ -n "$CACHE_HOST" ]]; do
				#for each file in the hosts file
				#remove all whitespace (mangles comments but ensures valid config files)
				echo "host: $CACHE_HOST"
				CACHE_HOST=${CACHE_HOST//[[:space:]]/}
				echo "new host: $CACHE_HOST"
				if [[ -n "${CACHE_HOST}" && "${CACHE_HOST}" != \#* ]]; then
					#Use sed to replace . with \. and * with .*
					REGEX_CACHE_HOST=$(sed -e "s#\.#\\\.#g" -e "s#\*#\.\*#g" <<< ${CACHE_HOST})
					echo "    ~.*£££.*?${REGEX_CACHE_HOST} ${CACHE_IDENTIFIER};" >> $OUTPUTFILE
				fi
			done
		done
	done
done
echo "}" >> $OUTPUTFILE

# Without domains every service would fall back to its host name as cache key.
# The container would start, but nothing already cached would be found any more.
MAPPED_HOSTS=$(grep -c '^    ~\.\*' $OUTPUTFILE || true)
if [[ "${MAPPED_HOSTS}" -eq 0 ]]; then
	echo "ERROR: No cache domains found in /data/cachedomains"
	echo "ABORTING STARTUP TO AVOID IGNORING THE EXISTING CACHE"
	echo "Check the internet connection of the container and CACHE_DOMAINS_REPO/CACHE_DOMAINS_BRANCH"
	exit 1
fi
echo "Mapped ${MAPPED_HOSTS} cache domains"
cat $OUTPUTFILE
cp $OUTPUTFILE /etc/nginx/conf.d/30_maps.conf
rm -rf $TEMP_PATH
