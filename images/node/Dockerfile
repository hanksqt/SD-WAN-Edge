# Every lab node starts from this: tools plus the sdwan package (agent, controller,
# voip). Build context is the repo root so the package can be installed.
FROM ubuntu:24.04
ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      iproute2 iputils-ping nftables tcpdump curl ca-certificates procps netcat-openbsd \
      iperf3 python3 python3-venv \
 && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md /src/
COPY sdwan /src/sdwan
RUN python3 -m venv /opt/sdwan \
 && /opt/sdwan/bin/pip install --no-cache-dir /src \
 && ln -s /opt/sdwan/bin/sdwan /usr/local/bin/sdwan
CMD ["sleep", "infinity"]
