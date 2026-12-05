#!/bin/sh
# Generate the pgAdmin connection from this machine's .env (passed by compose),
# so every developer sees their own local database without typing anything.
# Files live in /tmp inside the container only; nothing is written to git.
set -eu
umask 077
printf 'db:5432:*:%s:%s\n' "$APP_DB_USER" "$APP_DB_PASSWORD" > /tmp/pgpass
cat > /tmp/servers.json <<JSON
{
  "Servers": {
    "1": {
      "Name": "SmartCampus (local)",
      "Group": "SmartCampus",
      "Host": "db",
      "Port": 5432,
      "MaintenanceDB": "$APP_DB_NAME",
      "Username": "$APP_DB_USER",
      "PassFile": "/tmp/pgpass",
      "SSLMode": "prefer"
    }
  }
}
JSON
exec /entrypoint.sh
