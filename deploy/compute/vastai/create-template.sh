#!/bin/sh
# Create (or print) the private Vast.ai template of the BeMeshLink GPU worker.
#
#   pip install vastai && vastai set api-key <key>     # once
#   sh deploy/compute/vastai/create-template.sh         # prints the template's hash
#   vastai search offers "$(sh deploy/compute/vastai/create-template.sh --search)" -o dph
#   vastai create instance <offer id> --template_hash <hash> [--bid_price <$/h> for interruptible]
#
# The instance runs onstart.sh, downloaded from GitHub at BEMESH_REF: it enrolls itself (community
# mode must be open in /admin), needs no secret and opens no port. Options (env): BEMESH_REF (main),
# BEMESH_REPO, BEMESH_WORKER_ORIGIN, BEMESH_VAST_CPU=1, BEMESH_VAST_IMAGE, BEMESH_VAST_TAG.
set -eu

REPO="${BEMESH_REPO:-0xmagicduck/bemeshlink.app}"
REF="${BEMESH_REF:-main}"
ORIGIN="${BEMESH_WORKER_ORIGIN:-https://workers.bemeshlink.app}"
# Any image with Python 3.10+ works (CuPy's [ctk] extra brings the CUDA libraries); this one is
# cached on most Vast hosts, so the instance starts quickly.
IMAGE="${BEMESH_VAST_IMAGE:-pytorch/pytorch}"
TAG="${BEMESH_VAST_TAG:-2.5.1-cuda12.4-cudnn9-runtime}"
# One recent NVIDIA card is enough; the map needs ~3 GB of GPU memory and little bandwidth.
SEARCH="${BEMESH_VAST_SEARCH:-num_gpus>=1 gpu_ram>=8 cuda_vers>=12.4 compute_cap>=750 reliability>0.97 inet_down>=50 disk_space>=20 rentable=true}"

if [ "${1:-}" = --search ]; then
  echo "$SEARCH"
  exit 0
fi
command -v vastai >/dev/null 2>&1 || { echo "vastai CLI missing: pip install vastai" >&2; exit 1; }

url="https://raw.githubusercontent.com/$REPO/$REF/deploy/compute/vastai/onstart.sh"
# Python, not curl: the image need not have curl.
onstart="python3 -c \"import urllib.request; open('/root/bemeshlink-onstart.sh', 'wb').write(urllib.request.urlopen(urllib.request.Request('$url', headers={'User-Agent': 'BeMeshLink-worker'}), timeout=60).read())\" && bash /root/bemeshlink-onstart.sh"
env="-e BEMESH_REPO=$REPO -e BEMESH_REF=$REF -e BEMESH_WORKER_ORIGIN=$ORIGIN"
[ "${BEMESH_VAST_CPU:-0}" = 1 ] && env="$env -e BEMESH_VAST_CPU=1"

vastai create template \
  --name "bemeshlink-worker-gpu" \
  --desc "BeMeshLink community worker: computes tiles of the national MeshCore coverage map (outbound HTTPS only)" \
  --image "$IMAGE" --image_tag "$TAG" \
  --env "$env" \
  --onstart-cmd "$onstart" \
  --search_params "$SEARCH" \
  --disk_space 20 \
  --ssh --direct
