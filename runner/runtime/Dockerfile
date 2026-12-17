# The Linux userland every runner tool runs in. build.sh saves it as a Docker
# archive (1.0.x apps) and exports it as a rootfs tarball, which newer apps
# extract and sandbox with this image's own bubblewrap (or the host's).
ARG MINIFORGE_IMAGE=condaforge/miniforge3
FROM ${MINIFORGE_IMAGE}
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      bubblewrap bzip2 ca-certificates coreutils curl diffutils file findutils gawk git \
      grep gzip less libgomp1 pigz procps python3 tar tzdata unzip wget \
      xz-utils zip zstd \
 && rm -rf /var/lib/apt/lists/*
RUN mkdir -p /work /tmp /inputs /conda
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8
