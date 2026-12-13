<?php
require __DIR__ . '/bootstrap.php';

function gift_code_same_origin()
{
    $origin = isset($_SERVER['HTTP_ORIGIN']) ? $_SERVER['HTTP_ORIGIN'] : '';
    $host = isset($_SERVER['HTTP_HOST']) ? $_SERVER['HTTP_HOST'] : '';
    $scheme = isset($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off' ? 'https' : 'http';
    $expectedOrigin = $scheme . '://' . $host;
    if ($origin === '' || $host === '' || !hash_equals($expectedOrigin, $origin)) {
        json_response(403, array('error' => 'Запрос отклонён по политике источника.'));
    }
}

function gift_code_user(PDO $db)
{
    start_secure_session();
    if (!isset($_SESSION['user_uuid']) || !isset($_SESSION['user_login'])) {
        json_response(401, array('error' => 'Авторизация требуется.'));
    }

    $statement = $db->prepare('SELECT uuid, status FROM users WHERE uuid = :uuid LIMIT 1');
    $statement->execute(array(':uuid' => $_SESSION['user_uuid']));
    $user = $statement->fetch();
    if (!$user || $user['status'] !== 'active') {
        json_response(401, array('error' => 'Авторизация требуется.'));
    }
    return $user;
}

function gift_code_has_full_access(PDO $db, $userUuid)
{
    $statement = $db->prepare(
        'SELECT 1 FROM user_code WHERE user_id = :user_id AND used = TRUE LIMIT 1'
    );
    $statement->execute(array(':user_id' => $userUuid));
    return (bool) $statement->fetchColumn();
}

function gift_code_reject(PDO $db, $attemptKey)
{
    $attempts = record_failed_login($db, $attemptKey);
    if ($attempts >= 5) {
        header('Retry-After: 900');
        json_response(429, array('error' => 'Слишком много попыток. Повтори через 15 минут.'));
    }
    json_response(422, array('error' => 'Некорректный код.'));
}

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    json_response(405, array('error' => 'Разрешены только POST-запросы.'));
}

gift_code_same_origin();
$action = isset($_GET['action']) ? $_GET['action'] : '';
$payload = request_payload();

try {
    $db = database();
    $user = gift_code_user($db);

    if ($action === 'status') {
        json_response(200, array('full_access' => gift_code_has_full_access($db, $user['uuid'])));
    }

    if ($action !== 'redeem') {
        json_response(404, array('error' => 'Неизвестное действие API.'));
    }

    $attemptKey = 'gift-code:' . $user['uuid'];
    if (login_is_rate_limited($db, $attemptKey)) {
        header('Retry-After: 900');
        json_response(429, array('error' => 'Слишком много попыток. Повтори через 15 минут.'));
    }
    $code = isset($payload['code']) ? $payload['code'] : null;
    if (!is_string($code) || preg_match('/^[0-9]{4}-[0-9]{4}$/', $code) !== 1) {
        gift_code_reject($db, $attemptKey);
    }

    $db->beginTransaction();
    $statement = $db->prepare('SELECT uuid FROM users WHERE uuid = :uuid FOR UPDATE');
    $statement->execute(array(':uuid' => $user['uuid']));
    $statement = $db->prepare(
        'SELECT code FROM user_code WHERE code = :code AND active = TRUE AND used = FALSE AND user_id IS NULL FOR UPDATE'
    );
    $statement->execute(array(':code' => $code));
    if (!$statement->fetch()) {
        $db->rollBack();
        gift_code_reject($db, $attemptKey);
    }
    $statement = $db->prepare(
        'UPDATE user_code SET user_id = :user_id, used = TRUE WHERE code = :code AND active = TRUE AND used = FALSE AND user_id IS NULL'
    );
    $statement->execute(array(':user_id' => $user['uuid'], ':code' => $code));
    if ($statement->rowCount() !== 1) {
        $db->rollBack();
        gift_code_reject($db, $attemptKey);
    }
    $db->commit();
    clear_failed_logins($db, $attemptKey);
    json_response(200, array('full_access' => true));
} catch (Throwable $error) {
    if (isset($db) && $db instanceof PDO && $db->inTransaction()) {
        $db->rollBack();
    }
    error_log('Tipotop gift-code API error: ' . $error->getMessage());
    json_response(500, array('error' => 'Внутренняя ошибка сервера.'));
}
