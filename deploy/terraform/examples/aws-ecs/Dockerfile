# The Gateway image plus this folder's gateway.yaml and the CA that signs RDS certificates. See README.md.
ARG GATEWAY_IMAGE=webrouter-gateway:local
FROM ${GATEWAY_IMAGE}
USER root
ADD https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /tmp/rds.pem
# SSL_CERT_FILE replaces the built-in CAs, so the file holds the public ones too: vendor calls need them.
RUN cat /etc/ssl/certs/ca-certificates.crt /tmp/rds.pem > /etc/ssl/certs/webrouter-gateway.pem \
    && chmod 0644 /etc/ssl/certs/webrouter-gateway.pem && rm /tmp/rds.pem \
    && mkdir /etc/webrouter-gateway
# The folder exists before this: COPY would give a folder it makes the file's mode, which closes it to the Gateway.
COPY --chmod=0644 gateway.yaml /etc/webrouter-gateway/gateway.yaml
ENV SSL_CERT_FILE=/etc/ssl/certs/webrouter-gateway.pem \
    WEB_ROUTER_GATEWAY_CONFIG=/etc/webrouter-gateway/gateway.yaml
USER webrouter
