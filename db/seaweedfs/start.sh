#!/bin/sh
# SA-42: start SeaweedFS with its S3 gateway. The S3 keys come from the
# developer's .env (never committed) and are written to a config file that
# exists only inside the container.
set -eu

: "${S3_ACCESS_KEY:?S3_ACCESS_KEY must be set in .env}"
: "${S3_SECRET_KEY:?S3_SECRET_KEY must be set in .env}"

umask 077
cat > /tmp/s3.json <<JSON
{
  "identities": [
    {
      "name": "smartcampus-backend",
      "credentials": [{"accessKey": "${S3_ACCESS_KEY}", "secretKey": "${S3_SECRET_KEY}"}],
      "actions": ["Admin", "Read", "List", "Tagging", "Write"]
    }
  ]
}
JSON

exec weed server \
  -dir=/data \
  -s3 \
  -s3.port=8333 \
  -s3.config=/tmp/s3.json \
  -master.volumeSizeLimitMB=256 \
  -volume.max=0 \
  -master.telemetry=false
