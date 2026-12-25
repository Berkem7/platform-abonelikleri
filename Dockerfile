# Yayın görüntüsü: web sunucusu ve işçi süreci aynı konteynerde (scripts/serve.py). Kurulum adımları: YAYIN.md
FROM mysql:8.4-oraclelinux9 AS mysql

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PLAYWRIGHT_BROWSERS_PATH=/opt/playwright

# Günlük yedek için MySQL'in kendi programları (Debian'daki MariaDB sürümü aynı seçenekleri tanımaz)
COPY --from=mysql /usr/bin/mysqldump /usr/bin/mysql /usr/local/bin/

WORKDIR /srv/site
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock \
 && python -m playwright install --with-deps chromium \
 && mysqldump --version && mysql --version \
 && useradd --create-home --uid 10001 site

COPY . .
# Kod root'a aittir: siteyi çalıştıran kullanıcı dosyaları değiştiremez. Yazılabilen tek yer /data
ENV HOME=/home/site APP_ENV=production HOST=0.0.0.0 PORT=8000 DATA_DIR=/data \
    BROWSER_CHANNEL= BROWSER_SANDBOX=false KEEP_AWAKE_COMMAND= MYSQL_BIN_DIR=
EXPOSE 8000
# Kalıcı disk root adına bağlanır; sahibi düzeltilir ve site yetkisiz kullanıcıyla başlar
CMD ["sh", "-c", "mkdir -p /data && chown site:site /data && exec setpriv --reuid=site --regid=site --init-groups --no-new-privs python -m scripts.serve"]
