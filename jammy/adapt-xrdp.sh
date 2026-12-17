#!/bin/bash
# Правки для Ubuntu 22.04 поверх копии extras/xrdp (оригинал для 24.04 не меняется).
# ffmpeg в 22.04 — 4.4: нет AVChannelLayout/ch_layout (появились в 5.1), пишем старым API.
set -euo pipefail
P="$1/avix-audio.patch"
sed -i \
  -e 's|^+    g_aac_ctx->ch_layout = (AVChannelLayout)AV_CHANNEL_LAYOUT_STEREO;|+    g_aac_ctx->channel_layout = AV_CH_LAYOUT_STEREO; g_aac_ctx->channels = 2;|' \
  -e 's|^+    g_aac_frame->ch_layout = g_aac_ctx->ch_layout;|+    g_aac_frame->channel_layout = AV_CH_LAYOUT_STEREO; g_aac_frame->channels = 2;|' "$P"
! grep -n 'ch_layout\b\|AVChannelLayout' "$P" | grep -v channel_layout
echo "adapt-xrdp: ok"
