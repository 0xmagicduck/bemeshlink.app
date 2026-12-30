# The gateway of the telephone line: its own image, user and container, independent of the site (README.md, in French).
#   docker build --no-cache -t bemeshlink-phone:<tag> deploy/phone
FROM alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e AS made
RUN apk add --no-cache python3 python3-dev build-base cmake ninja git linux-headers ffmpeg

# Piper publishes nothing for Alpine: its one compiled file is made here.
ADD --checksum=sha256:f058bbda4dcba0ef028ca924208e5405cde32c96b44fe3b29ba06026a28dd4ba https://files.pythonhosted.org/packages/source/p/piper-tts/piper_tts-1.9.3.tar.gz /piper.tgz
RUN mkdir /piper && tar xzf /piper.tgz -C /piper --strip-components 1 && cd /piper \
 && cmake -S . -B made -G Ninja -DCMAKE_BUILD_TYPE=Release && cmake --build made \
 && cp made/espeakbridge.so src/piper_tts/ && rm -rf src/piper_tts/train src/piper_tts/hebrew src/piper_tts/templates src/piper_tts/img

# The voices of read_aloud (their licences: README.md). "fr-be" makes the French one say "septante".
ARG VOICES=https://huggingface.co/rhasspy/piper-voices/resolve/b35e8d70c72a6e090b48d2886a80bce91d8a9593
ADD --checksum=sha256:b1d946fd68d0347155fa59bce0a018924abbef3c1561181db45ca463d83963ef $VOICES/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx /voices/fr.onnx
ADD --checksum=sha256:3b3efdbcdcae930c40d8255527170ec5c87bf05e510b67f53d75fd028df40f43 $VOICES/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx.json /voices/fr.onnx.json
ADD --checksum=sha256:2f12aea027806c24a0e9fb00080d2ee4cb0954604cc74e2fcdfe40b5d1015a09 $VOICES/nl/nl_BE/nathalie/medium/nl_BE-nathalie-medium.onnx /voices/nl.onnx
ADD --checksum=sha256:eb3acc456a61317d72c34a5ca97a047e60a6e7b8b31a9b9cb9318d5217374034 $VOICES/nl/nl_BE/nathalie/medium/nl_BE-nathalie-medium.onnx.json /voices/nl.onnx.json
ADD --checksum=sha256:2e0a55e140de672aa19b182602b407607bd2e6c35fc6020c0b1516053c02e995 $VOICES/en/en_GB/cori/medium/en_GB-cori-medium.onnx /voices/en.onnx
ADD --checksum=sha256:7204f5ead17759278419129290e51ebb414f09f7ac6cd0e567532592956bbbac $VOICES/en/en_GB/cori/medium/en_GB-cori-medium.onnx.json /voices/en.onnx.json
RUN sed -i 's/"voice": "fr"$/"voice": "fr-be"/' /voices/fr.onnx.json && grep -q fr-be /voices/fr.onnx.json && chmod -R a+rX /voices

COPY sounds /sounds
RUN mkdir /wav && for file in /sounds/*.mp3; do ffmpeg -v error -i "$file" -ar 8000 -ac 1 "/wav/$(basename "$file" .mp3).wav" || exit 1; done

FROM alpine:3.25.1@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e
RUN apk add --no-cache 'asterisk=~22' 'asterisk-srtp=~22' ca-certificates python3 py3-onnxruntime sox \
 && rm -rf /etc/asterisk && mkdir /etc/asterisk && cd /etc/asterisk \
 && ln -s /run/asterisk/pjsip.conf pjsip.conf \
 && printf '[general]\nenable = no\n' | tee cdr.conf > cel.conf && printf '[general]\nenabled = no\n' | tee manager.conf > http.conf \
 && printf '[general]\n' | tee ccss.conf features.conf udptl.conf > pjproject.conf && touch acl.conf stasis.conf
# a library of ONNX that reports to its maker unless told not to
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/opt/piper ORT_DISABLE_TELEMETRY=1
COPY --from=made /piper/src/piper_tts /opt/piper/piper_tts
COPY --from=made /voices /opt/phone/voices
COPY --from=made /wav /opt/phone/sounds
COPY asterisk/asterisk.conf asterisk/extensions.conf asterisk/indications.conf asterisk/logger.conf asterisk/modules.conf asterisk/rtp.conf /etc/asterisk/
COPY asterisk/pjsip.conf /app/asterisk/
COPY --chmod=755 gateway.py /app/
USER 5060:5060
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s CMD asterisk -rx 'pjsip show registrations' | grep -q Registered
ENTRYPOINT ["/app/gateway.py", "start"]
