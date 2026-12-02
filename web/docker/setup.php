<?php
declare(strict_types=1);

/**
 * Dựng website CHẠY THỬ trong Docker (dịch vụ `web-init` của docker-compose.yml ở thư mục gốc). Chạy mỗi lần khởi động,
 * chạy lại không mất gì:
 *   chờ MariaDB → ghi /data/config.php (giữ app_key) → tạo/nâng bảng → lần đầu nạp dữ liệu mẫu + tài khoản thử
 *   → bảo đảm 3 khóa API cho AI Company (đọc catalog, gửi nháp, xuất bản) và ghi vào /handoff/website.json.
 * Khóa trong tệp mà không còn hiệu lực trên website (vd CSDL vừa làm lại) thì tạo khóa mới, khóa "aico-*" cũ bị tắt.
 * Không dùng cho Hostinger (ở đó dùng install.sh).
 */

$env = fn(string $k, string $d = ''): string => (string)(getenv($k) ?: $d);
$data = $env('XUONG_DATA', '/data');
$handoff = $env('XUONG_HANDOFF', '/handoff');
$web = dirname(__DIR__);
$db = [
    'host' => $env('XUONG_DB_HOST', 'web-db'),
    'port' => (int)$env('XUONG_DB_PORT', '3306'),
    'name' => $env('XUONG_DB_NAME', 'moctam'),
    'user' => $env('XUONG_DB_USER', 'moctam'),
    'password' => $env('XUONG_DB_PASSWORD'),
];
function say(string $m): void { echo "  • $m\n"; flush(); }
function fail(string $m): never { fwrite(STDERR, "✘ $m\n"); exit(1); }
function php_run(array $args): array
{
    exec(escapeshellarg(PHP_BINARY) . ' ' . implode(' ', array_map('escapeshellarg', $args)) . ' 2>&1', $out, $code);
    return [$code, trim(implode("\n", $out))];
}

umask(0077); // config + app_key chỉ chủ sở hữu đọc được
echo "Website chạy thử: chuẩn bị\n";
if ($db['password'] === '') fail('Thiếu XUONG_DB_PASSWORD (tệp .env ở thư mục gốc).');

// ------------------------------------------------------------- chờ CSDL
$pdo = null;
for ($i = 0; $i < 60 && !$pdo; $i++) {
    try {
        $pdo = new PDO("mysql:host={$db['host']};port={$db['port']};dbname={$db['name']};charset=utf8mb4", $db['user'], $db['password'],
            [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION, PDO::ATTR_TIMEOUT => 3]);
    } catch (PDOException $e) {
        $last = $e->getMessage();
        sleep(2);
    }
}
if (!$pdo) fail('Không kết nối được MariaDB của website: ' . ($last ?? ''));
say('CSDL ' . $db['name'] . ' (' . $pdo->query('SELECT VERSION()')->fetchColumn() . ')');

// ------------------------------------------------------------- cấu hình
foreach (["$data/storage/logs", "$data/storage/backups", "$web/public_html/uploads/products"] as $d) {
    if (!is_dir($d) && !mkdir($d, 0775, true)) fail("Không tạo được thư mục $d");
}
$keyFile = "$data/app_key";
if (!is_file($keyFile)) file_put_contents($keyFile, bin2hex(random_bytes(32)));
$config = [
    'debug' => false,
    'base_url' => rtrim($env('XUONG_BASE_URL', 'http://localhost:8080'), '/'),
    'db' => $db,
    'app_key' => trim((string)file_get_contents($keyFile)),
    'session' => ['name' => 'moctam_docker', 'secure' => false, 'admin_idle_minutes' => 480],
    'paths' => ['logs' => "$data/storage/logs", 'backups' => "$data/storage/backups", 'uploads' => "$web/public_html/uploads"],
    'trusted_proxy' => false,
    'rate_limit' => true,
    'oauth' => ['google' => ['client_id' => '', 'client_secret' => ''], 'facebook' => ['client_id' => '', 'client_secret' => '', 'graph_version' => 'v26.0']],
];
$cfgFile = "$data/config.php";
file_put_contents("$cfgFile.tmp", "<?php\n// Cấu hình website CHẠY THỬ trong Docker (tạo bởi web/docker/setup.php mỗi lần khởi động).\nreturn " . var_export($config, true) . ";\n");
rename("$cfgFile.tmp", $cfgFile);
putenv("XUONG_CONFIG=$cfgFile");
say('Cấu hình ' . $config['base_url']);

// ------------------------------------------------------------- bảng + dữ liệu mẫu
[$code, $out] = php_run(["$web/bin/migrate.php"]);
if ($code !== 0) fail("Tạo bảng lỗi:\n$out");
say(str_contains($out, 'Không có migration mới') ? 'Bảng đã có sẵn' : 'Đã tạo/nâng bảng');
if ((int)$pdo->query('SELECT COUNT(*) FROM products')->fetchColumn() === 0) {
    [$code, $out] = php_run(["$web/bin/seed.php", '--demo-users']);
    if ($code !== 0) fail("Nạp dữ liệu mẫu lỗi:\n$out");
    [$code, $out] = php_run(["$web/bin/seed_orders.php", '20']);
    say('Đã nạp dữ liệu mẫu (sản phẩm, FAQ, blog, tài khoản thử)' . ($code === 0 ? ' + đơn mẫu 90 ngày' : ''));
} else {
    say('Giữ dữ liệu đã có');
}

// ------------------------------------------------------------- khóa API cho AI Company
$want = ['read' => 'catalog:read', 'drafts' => 'drafts:write', 'publish' => 'content:publish'];
$file = "$handoff/website.json";
$cur = is_file($file) ? json_decode((string)file_get_contents($file), true) : null;
$valid = is_array($cur);
foreach ($want as $kind => $scope) {
    if (!$valid) break;
    $k = (string)($cur["{$kind}_key"] ?? '');
    $st = $pdo->prepare('SELECT 1 FROM api_keys WHERE key_hash = ? AND scopes = ? AND is_active = 1');
    $st->execute([hash('sha256', $k), $scope]);
    $valid = $k !== '' && (bool)$st->fetchColumn();
}
$internal = rtrim($env('XUONG_INTERNAL_URL', 'http://web:8080'), '/');
if ($valid && ($cur['base_url'] ?? '') === $internal) {
    say('Khóa API cho AI Company còn hiệu lực');
} else {
    $pdo->exec("UPDATE api_keys SET is_active = 0 WHERE name LIKE 'aico-%'");
    $out = ['base_url' => $internal, 'public_url' => $config['base_url']];
    $ins = $pdo->prepare('INSERT INTO api_keys (name, key_prefix, key_hash, scopes, created_at) VALUES (?,?,?,?,UTC_TIMESTAMP())');
    foreach ($want as $kind => $scope) {
        $key = 'xk_' . bin2hex(random_bytes(24));
        $ins->execute(["aico-$kind", substr($key, 0, 8), hash('sha256', $key), $scope]);
        $out["{$kind}_key"] = $key;
    }
    if (!is_dir($handoff) && !mkdir($handoff, 0755, true)) fail("Không tạo được thư mục $handoff");
    file_put_contents("$file.tmp", json_encode($out, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES));
    chmod("$file.tmp", 0644); // chỉ dịch vụ connect-website gắn volume này (đọc), người dùng app (uid 10001) phải đọc được
    rename("$file.tmp", $file);
    say('Đã tạo 3 khóa API cho AI Company (đọc catalog, gửi nháp, xuất bản)');
}
echo "✔ Website chạy thử sẵn sàng: {$config['base_url']}\n";
