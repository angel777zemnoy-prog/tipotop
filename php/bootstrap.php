<?php
/* Shared helpers for the Tipotop PHP 8.3/MySQL account API. */

function app_config()
{
    $config = array(
        'dsn' => '',
        'user' => '',
        'password' => '',
        'environment' => 'production',
    );

    $localConfig = __DIR__ . '/config.local.php';
    if (is_file($localConfig)) {
        $localValues = require $localConfig;
        if (is_array($localValues)) {
            $config = array_merge($config, $localValues);
        }
    }

    $environment = array(
        'dsn' => getenv('TIPOTOP_DB_DSN'),
        'user' => getenv('TIPOTOP_DB_USER'),
        'password' => getenv('TIPOTOP_DB_PASSWORD'),
        'environment' => getenv('TIPOTOP_APP_ENV'),
    );
    foreach (array('dsn', 'user', 'password', 'environment') as $key) {
        if ($environment[$key] !== false && $environment[$key] !== '') {
            $config[$key] = $environment[$key];
        }
    }

    return $config;
}

function database()
{
    static $connection = null;
    if ($connection instanceof PDO) {
        return $connection;
    }

    $config = app_config();
    if ($config['dsn'] === '' || $config['user'] === '') {
        throw new RuntimeException('Database configuration is missing.');
    }

    $connection = new PDO($config['dsn'], $config['user'], $config['password'], array(
        PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
        PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
        PDO::ATTR_EMULATE_PREPARES => false,
    ));

    if ($connection->getAttribute(PDO::ATTR_DRIVER_NAME) !== 'mysql') {
        throw new RuntimeException('Tipotop requires a MySQL PDO connection.');
    }

    return $connection;
}

function json_response($status, array $payload)
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo json_encode($payload, JSON_UNESCAPED_UNICODE);
    exit;
}

function request_payload()
{
    $raw = file_get_contents('php://input');
    $payload = json_decode($raw, true);
    if (!is_array($payload)) {
        json_response(400, array('error' => 'Ожидается JSON-запрос.'));
    }
    return $payload;
}

function normalized_login($value)
{
    if (!is_string($value)) {
        return null;
    }

    $login = strtolower($value);
    if (!preg_match('/^[a-z0-9]{6,10}$/', $login)) {
        return null;
    }

    return $login;
}

function valid_password($value)
{
    return is_string($value) && preg_match('/^[0-9]{6}$/', $value) === 1;
}

function uuid_v4()
{
    $bytes = random_bytes(16);
    $bytes[6] = chr((ord($bytes[6]) & 0x0f) | 0x40);
    $bytes[8] = chr((ord($bytes[8]) & 0x3f) | 0x80);
    $hex = bin2hex($bytes);

    return substr($hex, 0, 8) . '-' . substr($hex, 8, 4) . '-' . substr($hex, 12, 4) . '-'
        . substr($hex, 16, 4) . '-' . substr($hex, 20, 12);
}

function login_exists(PDO $db, $login)
{
    $statement = $db->prepare('SELECT 1 FROM users WHERE login = :login LIMIT 1');
    $statement->execute(array(':login' => $login));
    return (bool) $statement->fetchColumn();
}

function is_duplicate_key_error(PDOException $error)
{
    $details = $error->errorInfo;
    return $error->getCode() === '23000'
        && is_array($details)
        && isset($details[1])
        && (int) $details[1] === 1062;
}

function suggested_login(PDO $db, $login)
{
    for ($number = 1; $number <= 999999; $number++) {
        $suffix = (string) $number;
        $candidate = substr($login, 0, 10 - strlen($suffix)) . $suffix;
        if (!login_exists($db, $candidate)) {
            return $candidate;
        }
    }

    throw new RuntimeException('Could not generate a unique login suggestion.');
}

function login_rate_key($login)
{
    return hash('sha256', $login);
}

function login_is_rate_limited(PDO $db, $login)
{
    $statement = $db->prepare(
        "SELECT attempts FROM login_rate_limits
         WHERE attempt_key = :attempt_key
           AND window_started_at > DATE_SUB(UTC_TIMESTAMP(6), INTERVAL 15 MINUTE)"
    );
    $statement->execute(array(':attempt_key' => login_rate_key($login)));
    $attempts = $statement->fetchColumn();
    return $attempts !== false && (int) $attempts >= 5;
}

function record_failed_login(PDO $db, $login)
{
    $statement = $db->prepare(
        "INSERT INTO login_rate_limits (attempt_key, attempts, window_started_at)
         VALUES (:attempt_key, 1, UTC_TIMESTAMP(6))
         ON DUPLICATE KEY UPDATE
           attempts = LAST_INSERT_ID(IF(window_started_at <= DATE_SUB(UTC_TIMESTAMP(6), INTERVAL 15 MINUTE), 1, attempts + 1)),
           window_started_at = IF(window_started_at <= DATE_SUB(UTC_TIMESTAMP(6), INTERVAL 15 MINUTE), UTC_TIMESTAMP(6), window_started_at)"
    );
    $statement->execute(array(':attempt_key' => login_rate_key($login)));
    if ($statement->rowCount() === 1) {
        return 1;
    }

    return (int) $db->lastInsertId();
}

function clear_failed_logins(PDO $db, $login)
{
    $statement = $db->prepare('DELETE FROM login_rate_limits WHERE attempt_key = :attempt_key');
    $statement->execute(array(':attempt_key' => login_rate_key($login)));
}

function start_secure_session()
{
    if (session_status() === PHP_SESSION_ACTIVE) {
        return;
    }

    $secure = isset($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off';
    session_set_cookie_params(array(
        'lifetime' => 0,
        'path' => '/',
        'secure' => $secure,
        'httponly' => true,
        'samesite' => 'Lax',
    ));
    session_start();
}
