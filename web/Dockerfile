# Website CHẠY THỬ trong Docker (dùng bởi docker-compose.yml ở thư mục gốc: chay.cmd / ./chay.sh).
# Hostinger không dùng tệp này (ở đó dùng install.sh). Cùng ảnh cho 3 dịch vụ: web-init (setup.php), web (máy chủ), web-cron.
FROM php:8.3-cli-alpine
RUN apk add --no-cache icu-libs \
 && apk add --no-cache --virtual .build-deps $PHPIZE_DEPS icu-dev \
 && docker-php-ext-install -j"$(nproc)" pdo_mysql intl opcache \
 && apk del .build-deps
WORKDIR /app
COPY . /app
ENV XUONG_CONFIG=/data/config.php PHP_CLI_SERVER_WORKERS=4
EXPOSE 8080
CMD ["php", "-S", "0.0.0.0:8080", "-t", "public_html", "tests/devrouter.php"]
