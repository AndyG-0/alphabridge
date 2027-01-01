#!/bin/sh
# AlphaBridge installer and upgrader for Docker or Podman. Re-run it to upgrade; your .env and data are kept.
#
#   curl -fsSL https://github.com/AndyG-0/alphabridge/releases/latest/download/install.sh | sh
#   curl -fsSL https://github.com/AndyG-0/alphabridge/releases/latest/download/install.sh | sh -s -- --quadlet
#   sh install.sh --channel edge          # follow main instead of releases
#   sh install.sh --uninstall [--purge]   # stop and remove; --purge also deletes data and .env
#
# Options:
#   --channel stable|edge   stable (default) tracks the newest release; edge tracks every green build of main
#   --version X.Y.Z         pin a release (implies stable); use it to roll back
#   --dir PATH              install directory (default /opt/alphabridge as root, ~/alphabridge otherwise)
#   --runtime auto|podman|docker
#   --quadlet               run under systemd with Podman Quadlet units instead of compose
#   --port N                host port for the web UI (default 8088)
#   --bind ADDR             host address to publish on (default 0.0.0.0; 127.0.0.1 behind a local reverse proxy)
#   A re-run keeps the previous channel, port, bind address and compose/Quadlet choice unless you pass them again.
#   --yes                   never prompt (set EDGAR_IDENTITY in the environment to fill it in)
#   --no-start              write files only
#   --no-pull               use images already on this host (air-gapped installs, local builds)
#   --from-dir DIR          use deploy files from a checkout (DIR = repo/deploy) instead of downloading
#
# Environment: EDGAR_IDENTITY ("Name email", sent to the SEC with EDGAR requests), ALPHABRIDGE_REPO (owner/name),
#   ALPHABRIDGE_IMAGE_PREFIX (registry/name prefix of the two images, saved to .env; default ghcr.io/<repo>).
set -eu

REPO=${ALPHABRIDGE_REPO:-AndyG-0/alphabridge}
CHANNEL=
VERSION=
DIR=
RUNTIME=auto
QUADLET=
PORT=
BIND=
YES=0
START=1
PULL=1
FROM_DIR=
UNINSTALL=0
PURGE=0

say() { printf '%s\n' "$*"; }
warn() { printf 'install.sh: warning: %s\n' "$*" >&2; }
die() {
	printf 'install.sh: %s\n' "$*" >&2
	exit 1
}
have() { command -v "$1" >/dev/null 2>&1; }

while [ $# -gt 0 ]; do
	opt=$1
	val=
	case $opt in
	--*=*)
		val=${opt#*=}
		opt=${opt%%=*}
		;;
	--channel | --version | --dir | --runtime | --port | --bind | --from-dir)
		[ $# -ge 2 ] || die "$opt needs a value"
		val=$2
		shift
		;;
	esac
	case $opt in
	--channel) CHANNEL=$val ;;
	--version) VERSION=${val#v} ;;
	--dir) DIR=$val ;;
	--runtime) RUNTIME=$val ;;
	--port) PORT=$val ;;
	--bind) BIND=$val ;;
	--from-dir) FROM_DIR=$val ;;
	--quadlet) QUADLET=1 ;;
	--yes | -y) YES=1 ;;
	--no-start) START=0 ;;
	--no-pull) PULL=0 ;;
	--uninstall) UNINSTALL=1 ;;
	--purge) PURGE=1 ;;
	-h | --help)
		sed -n '2,/^set -eu/p' "$0" 2>/dev/null | sed '$d; s/^# \{0,1\}//' || say "see https://github.com/$REPO/blob/main/docs/install.md"
		exit 0
		;;
	*) die "unknown option: $opt (try --help)" ;;
	esac
	shift
done

if [ "$(id -u)" = 0 ]; then ROOT=1; else ROOT=0; fi
[ -n "$DIR" ] || if [ $ROOT = 1 ]; then DIR=/opt/alphabridge; else DIR=$HOME/alphabridge; fi
if [ $ROOT = 1 ]; then
	UNIT_DIR=/etc/containers/systemd
	SYSTEMCTL="systemctl"
else
	UNIT_DIR=${XDG_CONFIG_HOME:-$HOME/.config}/containers/systemd
	SYSTEMCTL="systemctl --user"
fi

# Defaults come from the previous install, if any, so a bare re-run upgrades in place.
env_get() { if [ -f "$DIR/.env" ]; then grep "^$1=" "$DIR/.env" | tail -n 1 | cut -d= -f2- || true; fi; }
if [ -z "$CHANNEL" ]; then
	if [ -z "$VERSION" ] && [ "$(env_get ALPHABRIDGE_VERSION)" = edge ]; then CHANNEL=edge; else CHANNEL=stable; fi
fi
PORT=${PORT:-$(env_get FRONTEND_PORT)}
PORT=${PORT:-8088}
BIND=${BIND:-$(env_get ALPHABRIDGE_BIND)}
BIND=${BIND:-0.0.0.0}
if [ -z "$QUADLET" ]; then
	if [ -f "$UNIT_DIR/alphabridge-backend.container" ]; then QUADLET=1; else QUADLET=0; fi
fi

case $CHANNEL in stable | edge) ;; *) die "--channel must be stable or edge" ;; esac
if [ -n "$VERSION" ]; then
	printf '%s' "$VERSION" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' || die "--version must look like 1.2.3"
	[ "$CHANNEL" = stable ] || die "--version pins a stable release; drop --channel edge"
fi
printf '%s' "$PORT" | grep -Eq '^[0-9]+$' || die "--port must be a number"
# v0.1.0 predates v-prefixed image tags; newer releases are tagged :vX.Y.Z.
if [ "$VERSION" = 0.1.0 ]; then TAG=0.1.0; elif [ -n "$VERSION" ]; then TAG=v$VERSION; else TAG=$CHANNEL; fi
UNITS="alphabridge.network alphabridge-data.volume alphabridge-backend.container alphabridge-frontend.container"

# --- runtime -------------------------------------------------------------------------------------------------------
if [ "$RUNTIME" = auto ]; then
	if have podman; then RUNTIME=podman; elif have docker; then RUNTIME=docker; else
		die "install Podman (recommended) or Docker first: https://podman.io/docs/installation"
	fi
fi
case $RUNTIME in podman | docker) have "$RUNTIME" || die "$RUNTIME not found" ;; *) die "--runtime must be auto, podman or docker" ;; esac
if [ $QUADLET = 1 ]; then
	[ "$RUNTIME" = podman ] || die "--quadlet needs podman"
	have systemctl || die "--quadlet needs systemd"
fi
compose() { (cd "$DIR" && "$RUNTIME" compose "$@"); }

# --- uninstall -----------------------------------------------------------------------------------------------------
if [ $UNINSTALL = 1 ]; then
	if [ -f "$UNIT_DIR/alphabridge-backend.container" ]; then
		$SYSTEMCTL stop alphabridge-frontend.service alphabridge-backend.service 2>/dev/null || true
		for u in $UNITS; do rm -f "$UNIT_DIR/$u"; done
		$SYSTEMCTL daemon-reload
		[ $PURGE = 1 ] && { podman volume rm -f alphabridge-data >/dev/null 2>&1 || true; }
	elif [ -f "$DIR/compose.yaml" ]; then
		if [ $PURGE = 1 ]; then compose down -v; else compose down; fi
	else
		die "no AlphaBridge install found in $DIR or $UNIT_DIR"
	fi
	if [ $PURGE = 1 ]; then
		rm -rf "$DIR"
		say "AlphaBridge removed, including its data and $DIR."
	else
		say "AlphaBridge stopped and removed. Data volume and $DIR/.env kept; --purge deletes them."
	fi
	exit 0
fi

# --- fetch deploy files --------------------------------------------------------------------------------------------
fetch() { # URL DEST
	if have curl; then curl -fsSL --retry 3 -o "$2" "$1" || die "download failed: $1"; elif have wget; then
		wget -q -O "$2" "$1" || die "download failed: $1"
	else
		die "need curl or wget"
	fi
}
sha256_check() { # run in the directory holding SHA256SUMS
	if have sha256sum; then sha256sum -c -; elif have shasum; then shasum -a 256 -c -; else
		warn "no sha256sum/shasum: skipping checksum verification"
		cat >/dev/null
	fi
}

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT INT TERM
mkdir -p "$STAGE/quadlet"
if [ -n "$FROM_DIR" ]; then
	[ -f "$FROM_DIR/compose.yaml" ] || die "$FROM_DIR/compose.yaml not found"
	cp "$FROM_DIR/compose.yaml" "$STAGE/"
	cp "$FROM_DIR"/quadlet/* "$STAGE/quadlet/"
	if [ -f "$FROM_DIR/env.example" ]; then cp "$FROM_DIR/env.example" "$STAGE/"; else cp "$FROM_DIR/../.env.example" "$STAGE/env.example"; fi
	SOURCE="local files in $FROM_DIR"
elif [ "$CHANNEL" = edge ]; then
	raw=https://raw.githubusercontent.com/$REPO/main
	fetch "$raw/deploy/compose.yaml" "$STAGE/compose.yaml"
	fetch "$raw/.env.example" "$STAGE/env.example"
	for u in $UNITS; do fetch "$raw/deploy/quadlet/$u" "$STAGE/quadlet/$u"; done
	SOURCE="main branch (edge)"
else
	if [ -n "$VERSION" ]; then base=https://github.com/$REPO/releases/download/v$VERSION; else
		base=https://github.com/$REPO/releases/latest/download
	fi
	for f in SHA256SUMS compose.yaml env.example quadlet.tar.gz; do fetch "$base/$f" "$STAGE/$f"; done
	(cd "$STAGE" && grep -E ' (compose\.yaml|env\.example|quadlet\.tar\.gz)$' SHA256SUMS | sha256_check) >/dev/null ||
		die "checksum mismatch in downloaded release files"
	tar -xzf "$STAGE/quadlet.tar.gz" -C "$STAGE"
	SOURCE="release ${VERSION:-latest}"
fi

# --- install directory and .env ------------------------------------------------------------------------------------
mkdir -p "$DIR"
cp "$STAGE/compose.yaml" "$DIR/compose.yaml"
cp "$STAGE/env.example" "$DIR/env.example"

random_secret() {
	if have openssl; then openssl rand -hex 32; else od -An -tx1 -N32 /dev/urandom | tr -d ' \n'; fi
}
set_env() { # KEY VALUE: replace the KEY= line in .env, or append it
	tmp="$DIR/.env.tmp"
	if grep -q "^$1=" "$DIR/.env"; then
		awk -v k="$1" -v v="$2" 'index($0, k "=") == 1 { print k "=" v; next } { print }' "$DIR/.env" >"$tmp"
	else
		cp "$DIR/.env" "$tmp"
		printf '%s=%s\n' "$1" "$2" >>"$tmp"
	fi
	cat "$tmp" >"$DIR/.env"
	rm -f "$tmp"
}
can_prompt() { [ $YES = 0 ] && (: </dev/tty) 2>/dev/null; }

NEW_ENV=0
if [ ! -f "$DIR/.env" ]; then
	NEW_ENV=1
	(umask 077 && cp "$STAGE/env.example" "$DIR/.env")
	set_env ACCESS_TOKEN "$(random_secret)"
	set_env APP_SECRET "$(random_secret)"
	identity=${EDGAR_IDENTITY:-}
	if [ -z "$identity" ] && can_prompt; then
		printf 'SEC EDGAR contact, "Name email" (Enter to set later in %s/.env): ' "$DIR" >/dev/tty
		read -r identity </dev/tty || identity=
	fi
	[ -n "$identity" ] && set_env EDGAR_IDENTITY "$identity"
fi
chmod 600 "$DIR/.env"
# Installer-managed settings (compose reads them from .env; Quadlet units get them written in).
set_env ALPHABRIDGE_VERSION "$TAG"
set_env FRONTEND_PORT "$PORT"
set_env ALPHABRIDGE_BIND "$BIND"

# --- start ---------------------------------------------------------------------------------------------------------
default_prefix=ghcr.io/$(printf '%s' "$REPO" | tr '[:upper:]' '[:lower:]')
image_prefix=${ALPHABRIDGE_IMAGE_PREFIX:-$(env_get ALPHABRIDGE_IMAGE_PREFIX)}
image_prefix=${image_prefix:-$default_prefix}
if [ "$image_prefix" != ghcr.io/andyg-0/alphabridge ]; then set_env ALPHABRIDGE_IMAGE_PREFIX "$image_prefix"; fi

if [ $QUADLET = 1 ]; then
	mkdir -p "$UNIT_DIR"
	for u in $UNITS; do
		sed -e "s|^Image=.*-backend:.*|Image=$image_prefix-backend:$TAG|" \
			-e "s|^Image=.*-frontend:.*|Image=$image_prefix-frontend:$TAG|" \
			-e "s|^EnvironmentFile=.*|EnvironmentFile=$DIR/.env|" \
			-e "s|^PublishPort=.*|PublishPort=$BIND:$PORT:8080|" \
			"$STAGE/quadlet/$u" >"$UNIT_DIR/$u"
	done
	MODE="systemd (Quadlet units in $UNIT_DIR)"
else
	compose version >/dev/null 2>&1 || die "'$RUNTIME compose' is not available: install docker-compose-plugin or podman-compose, or use --quadlet"
	MODE="$RUNTIME compose in $DIR"
fi

if [ $START = 0 ]; then
	say "Files written to $DIR ($SOURCE). Start with: $([ $QUADLET = 1 ] && echo "$SYSTEMCTL daemon-reload && $SYSTEMCTL start alphabridge-frontend" || echo "cd $DIR && $RUNTIME compose up -d")"
	exit 0
fi

[ $PULL = 1 ] && say "Pulling AlphaBridge $TAG images..."
if [ $QUADLET = 1 ]; then
	if [ $PULL = 1 ]; then
		for img in backend frontend; do podman pull -q "$image_prefix-$img:$TAG" >/dev/null; done
	fi
	$SYSTEMCTL daemon-reload
	# restart (not start) so a re-run picks up the new image; the backend backs up and migrates before serving.
	$SYSTEMCTL restart alphabridge-backend.service alphabridge-frontend.service
	if [ $ROOT = 0 ] && have loginctl && ! loginctl show-user "$(id -un)" -p Linger 2>/dev/null | grep -q yes; then
		warn "enable lingering so AlphaBridge keeps running after you log out: sudo loginctl enable-linger $(id -un)"
	fi
else
	if [ $PULL = 1 ]; then compose pull -q 2>/dev/null || compose pull; fi
	compose up -d
fi

say "Waiting for AlphaBridge to answer on port $PORT..."
url=http://127.0.0.1:$PORT/api/health
i=0
until { if have curl; then curl -fsS "$url"; else wget -qO- "$url"; fi; } >/dev/null 2>&1; do
	i=$((i + 1))
	[ $i -lt 90 ] || die "not healthy after 3 minutes; check: $([ $QUADLET = 1 ] && echo "journalctl $([ $ROOT = 0 ] && echo --user) -u alphabridge-backend" || echo "cd $DIR && $RUNTIME compose logs backend")"
	sleep 2
done

host=$(hostname 2>/dev/null || echo localhost)
say ""
say "AlphaBridge $TAG is running ($MODE, from $SOURCE)."
say "  Open:          http://$host:$PORT  (enter ACCESS_TOKEN from $DIR/.env in Settings)"
say "  Upgrade:       re-run this installer with the same options"
[ $QUADLET = 1 ] && say "  Auto-update:   $SYSTEMCTL enable --now podman-auto-update.timer"
if [ $NEW_ENV = 1 ]; then
	say ""
	say "  !! Back up $DIR/.env now. Losing APP_SECRET makes stored API keys and encrypted backups unreadable."
fi
