# The laptop database image: pgvector's Postgres 16 plus Python and `cryptography`, so backup.sh
# and restore.sh can stream pg_dump / pg_restore through manara_backup.py (AES-256-GCM) without
# writing plaintext anywhere. The scripts are mounted at /manara, not copied in.
FROM pgvector/pgvector:pg16
RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-cryptography \
    && rm -rf /var/lib/apt/lists/*
