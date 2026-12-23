# Headless xLights: saves sequences into a show folder and renders their .fseq.
# Keep XLIGHTS_VERSION the same as the xLights on the show PC.
FROM ubuntu:24.04
ARG XLIGHTS_VERSION=2026.22
ENV DEBIAN_FRONTEND=noninteractive XLIGHTS_VERSION=${XLIGHTS_VERSION}
RUN apt-get update && apt-get install -y --no-install-recommends python3-minimal libpython3-stdlib curl xvfb xauth ca-certificates \
    fonts-dejavu-core libgtk-3-0t64 libgl1 libglu1-mesa libegl1 libgl1-mesa-dri libsm6 libxxf86vm1 libasound2t64 libpulse0 \
    libcurl4t64 libnotify4 libsecret-1-0 libwebkit2gtk-4.1-0 mesa-vulkan-drivers libvulkan1 libxtst6 dbus-x11 procps tini \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /tmp/x.AppImage "https://github.com/xLightsSequencer/xLights/releases/download/${XLIGHTS_VERSION}/xLights-${XLIGHTS_VERSION}-x86_64.AppImage" \
    && cd /opt && chmod +x /tmp/x.AppImage && /tmp/x.AppImage --appimage-extract >/dev/null \
    && mv squashfs-root xlights && chmod -R a+rX xlights && rm /tmp/x.AppImage
COPY server.py /server.py
EXPOSE 5057
HEALTHCHECK --interval=60s --timeout=5s CMD curl -fs http://localhost:5057/health || exit 1
ENTRYPOINT ["/usr/bin/tini", "--", "python3", "-u", "/server.py"]
