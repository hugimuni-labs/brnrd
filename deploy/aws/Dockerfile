# The release workflow supplies the canonical, already smoke-tested image digest.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
COPY eu-west-3-bundle.pem /etc/brnrd/rds-ca.pem
COPY start.py /usr/local/bin/brnrd-aws-start.py
CMD ["python", "/usr/local/bin/brnrd-aws-start.py"]
