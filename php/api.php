<?php
require __DIR__ . '/bootstrap.php';

function authenticated_user(PDO $db)
{
    start_secure_session();
    if (!isset($_SESSION['user_uuid']) || !isset($_SESSION['user_login'])) {
        json_response(401, array('error' => 'Авторизация требуется.'));
    }

    $statement = $db->prepare('SELECT uuid, login, status FROM users WHERE uuid = :uuid LIMIT 1');
    $statement->execute(array(':uuid' => $_SESSION['user_uuid']));
    $user = $statement->fetch();
    if (!$user || $user['status'] !== 'active') {
        json_response(401, array('error' => 'Авторизация требуется.'));
    }

    return $user;
}

function enforce_same_origin()
{
    $origin = isset($_SERVER['HTTP_ORIGIN']) ? $_SERVER['HTTP_ORIGIN'] : '';
    $host = isset($_SERVER['HTTP_HOST']) ? $_SERVER['HTTP_HOST'] : '';
    $scheme = isset($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off' ? 'https' : 'http';
    $expectedOrigin = $scheme . '://' . $host;
    if ($origin === '' || $host === '' || !hash_equals($expectedOrigin, $origin)) {
        json_response(403, array('error' => 'Запрос отклонён по политике источника.'));
    }
}

function valid_gift_code($value)
{
    return is_string($value) && preg_match('/^[0-9]{4}-[0-9]{4}$/', $value) === 1;
}

function user_has_full_access(PDO $db, $userUuid)
{
    $statement = $db->prepare(
        'SELECT 1 FROM user_code WHERE user_id = :user_id AND used = TRUE LIMIT 1'
    );
    $statement->execute(array(':user_id' => $userUuid));
    return (bool) $statement->fetchColumn();
}

function reject_gift_code(PDO $db, $attemptKey)
{
    $attempts = record_failed_login($db, $attemptKey);
    if ($attempts >= 5) {
        header('Retry-After: 900');
        json_response(429, array('error' => 'Слишком много попыток. Повтори через 15 минут.'));
    }
    json_response(422, array('error' => 'Некорректный код.'));
}

function normalized_progress_map($value, $maxKey, $maxValue)
{
    if (!is_array($value) || (array_is_list($value) && $value !== array())) {
        return null;
    }

    $normalized = array();
    foreach ($value as $key => $item) {
        if ((!is_int($key) && !ctype_digit((string) $key)) || (int) $key < 1 || (int) $key > $maxKey
            || !is_int($item) || $item < 0 || $item > $maxValue) {
            return null;
        }
        $normalized[(string) (int) $key] = $item;
    }
    return $normalized;
}

function normalized_progress($value)
{
    if (!is_array($value) || (array_is_list($value) && $value !== array())) {
        return null;
    }

    $allowed = array('unlocked', 'stars', 'best', 'ecoBadges');
    foreach ($value as $key => $item) {
        if (!in_array($key, $allowed, true)) {
            return null;
        }
    }

    $progress = array('unlocked' => 1, 'stars' => array(), 'best' => array(), 'ecoBadges' => array());
    if (isset($value['unlocked'])) {
        if (!is_int($value['unlocked']) || $value['unlocked'] < 1 || $value['unlocked'] > 8) {
            return null;
        }
        $progress['unlocked'] = $value['unlocked'];
    }
    foreach (array('stars' => 3, 'best' => 100000) as $field => $maxValue) {
        if (isset($value[$field])) {
            $normalized = normalized_progress_map($value[$field], 8, $maxValue);
            if ($normalized === null) {
                return null;
            }
            $progress[$field] = $normalized;
        }
    }
    if (isset($value['ecoBadges'])) {
        if (!is_array($value['ecoBadges']) || (array_is_list($value['ecoBadges']) && $value['ecoBadges'] !== array())) {
            return null;
        }
        foreach ($value['ecoBadges'] as $key => $item) {
            if ((!is_int($key) && !ctype_digit((string) $key)) || (int) $key < 1 || (int) $key > 4 || $item !== true) {
                return null;
            }
            $progress['ecoBadges'][(string) (int) $key] = true;
        }
    }

    try {
        $encoded = json_encode($progress, JSON_UNESCAPED_UNICODE | JSON_THROW_ON_ERROR);
    } catch (JsonException $error) {
        return null;
    }
    return strlen($encoded) <= 65535 ? $encoded : null;
}

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    json_response(405, array('error' => 'Разрешены только POST-запросы.'));
}

enforce_same_origin();
$action = isset($_GET['action']) ? $_GET['action'] : '';
$payload = request_payload();

try {
    $db = database();

    if ($action === 'register') {
        $login = normalized_login(isset($payload['login']) ? $payload['login'] : null);
        $password = isset($payload['password']) ? $payload['password'] : null;
        if ($login === null) {
            json_response(422, array('error' => 'Логин: 6–10 латинских букв или цифр.'));
        }
        if (!valid_password($password)) {
            json_response(422, array('error' => 'Пароль должен содержать ровно 6 цифр.'));
        }
        if (login_exists($db, $login)) {
            json_response(409, array(
                'error' => 'Этот логин уже занят.',
                'suggested_login' => suggested_login($db, $login),
            ));
        }

        $uuid = uuid_v4();
        $statement = $db->prepare(
            'INSERT INTO users (uuid, login, password_hash, status) VALUES (:uuid, :login, :password_hash, :status)'
        );
        try {
            $statement->execute(array(
                ':uuid' => $uuid,
                ':login' => $login,
                ':password_hash' => password_hash($password, PASSWORD_DEFAULT),
                ':status' => 'active',
            ));
        } catch (PDOException $error) {
            if (is_duplicate_key_error($error)) {
                json_response(409, array(
                    'error' => 'Этот логин уже занят.',
                    'suggested_login' => suggested_login($db, $login),
                ));
            }
            throw $error;
        }

        start_secure_session();
        session_regenerate_id(true);
        $_SESSION['user_uuid'] = $uuid;
        $_SESSION['user_login'] = $login;
        json_response(201, array(
            'uuid' => $uuid,
            'login' => $login,
            'status' => 'active',
            'full_access' => false,
        ));
    }

    if ($action === 'me') {
        $user = authenticated_user($db);
        json_response(200, array(
            'uuid' => $user['uuid'],
            'login' => $user['login'],
            'status' => $user['status'],
            'full_access' => user_has_full_access($db, $user['uuid']),
        ));
    }

    if ($action === 'redeem_code') {
        $user = authenticated_user($db);
        $attemptKey = 'gift-code:' . $user['uuid'];
        if (login_is_rate_limited($db, $attemptKey)) {
            header('Retry-After: 900');
            json_response(429, array('error' => 'Слишком много попыток. Повтори через 15 минут.'));
        }
        $code = isset($payload['code']) ? $payload['code'] : null;
        if (!valid_gift_code($code)) {
            reject_gift_code($db, $attemptKey);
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
            reject_gift_code($db, $attemptKey);
        }
        $statement = $db->prepare(
            'UPDATE user_code SET user_id = :user_id, used = TRUE WHERE code = :code AND active = TRUE AND used = FALSE AND user_id IS NULL'
        );
        $statement->execute(array(':user_id' => $user['uuid'], ':code' => $code));
        if ($statement->rowCount() !== 1) {
            $db->rollBack();
            reject_gift_code($db, $attemptKey);
        }
        $db->commit();
        clear_failed_logins($db, $attemptKey);
        json_response(200, array('full_access' => true));
    }

    if ($action === 'progress_load') {
        $user = authenticated_user($db);
        $statement = $db->prepare('SELECT progress_json, revision, generation FROM user_progress WHERE user_uuid = :user_uuid LIMIT 1');
        $statement->execute(array(':user_uuid' => $user['uuid']));
        $stored = $statement->fetch();
        if (!$stored) {
            json_response(200, array('progress' => null, 'revision' => 0, 'generation' => 0));
        }

        $progress = json_decode($stored['progress_json'], true);
        if (!is_array($progress)) {
            throw new RuntimeException('Stored progress is invalid.');
        }
        json_response(200, array('progress' => $progress, 'revision' => (int) $stored['revision'], 'generation' => (int) $stored['generation']));
    }

    if ($action === 'progress_save') {
        $user = authenticated_user($db);
        $progress = normalized_progress(isset($payload['progress']) ? $payload['progress'] : null);
        if ($progress === null) {
            json_response(422, array('error' => 'Некорректные данные прогресса.'));
        }
        $revision = isset($payload['revision']) ? $payload['revision'] : null;
        $generation = isset($payload['generation']) ? $payload['generation'] : null;
        if (!is_int($revision) || $revision < 0 || !is_int($generation) || $generation < 0) {
            json_response(422, array('error' => 'Некорректная версия прогресса.'));
        }

        $db->beginTransaction();
        $statement = $db->prepare('SELECT uuid FROM users WHERE uuid = :uuid FOR UPDATE');
        $statement->execute(array(':uuid' => $user['uuid']));
        $statement = $db->prepare('SELECT progress_json, revision, generation FROM user_progress WHERE user_uuid = :user_uuid FOR UPDATE');
        $statement->execute(array(':user_uuid' => $user['uuid']));
        $stored = $statement->fetch();
        if (!$stored) {
            if ($revision !== 0 || $generation !== 0) {
                $db->rollBack();
                json_response(409, array('error' => 'Прогресс был обновлён в другом сеансе.', 'progress' => null, 'revision' => 0, 'generation' => 0));
            }
            $statement = $db->prepare('INSERT INTO user_progress (user_uuid, progress_json, revision, generation) VALUES (:user_uuid, :progress_json, 1, 0)');
            $statement->execute(array(':user_uuid' => $user['uuid'], ':progress_json' => $progress));
            $db->commit();
            json_response(200, array('saved' => true, 'revision' => 1, 'generation' => 0));
        }

        $currentRevision = (int) $stored['revision'];
        $currentGeneration = (int) $stored['generation'];
        if ($revision !== $currentRevision || $generation !== $currentGeneration) {
            $currentProgress = json_decode($stored['progress_json'], true);
            $db->rollBack();
            json_response(409, array('error' => 'Прогресс был обновлён в другом сеансе.', 'progress' => $currentProgress, 'revision' => $currentRevision, 'generation' => $currentGeneration));
        }
        $nextRevision = $currentRevision + 1;
        $statement = $db->prepare('UPDATE user_progress SET progress_json = :progress_json, revision = :revision, updated_at = UTC_TIMESTAMP(6) WHERE user_uuid = :user_uuid');
        $statement->execute(array(':progress_json' => $progress, ':revision' => $nextRevision, ':user_uuid' => $user['uuid']));
        $db->commit();
        json_response(200, array('saved' => true, 'revision' => $nextRevision, 'generation' => $currentGeneration));
    }

    if ($action === 'progress_reset') {
        $user = authenticated_user($db);
        $revision = isset($payload['revision']) ? $payload['revision'] : null;
        $generation = isset($payload['generation']) ? $payload['generation'] : null;
        if (!is_int($revision) || $revision < 0 || !is_int($generation) || $generation < 0) {
            json_response(422, array('error' => 'Некорректная версия прогресса.'));
        }
        $defaultProgress = normalized_progress(array());
        $db->beginTransaction();
        $statement = $db->prepare('SELECT uuid FROM users WHERE uuid = :uuid FOR UPDATE');
        $statement->execute(array(':uuid' => $user['uuid']));
        $statement = $db->prepare('SELECT revision, generation FROM user_progress WHERE user_uuid = :user_uuid FOR UPDATE');
        $statement->execute(array(':user_uuid' => $user['uuid']));
        $stored = $statement->fetch();
        $currentRevision = $stored ? (int) $stored['revision'] : 0;
        $currentGeneration = $stored ? (int) $stored['generation'] : 0;
        if ($revision !== $currentRevision || $generation !== $currentGeneration) {
            $db->rollBack();
            json_response(409, array('error' => 'Прогресс был обновлён в другом сеансе.', 'revision' => $currentRevision, 'generation' => $currentGeneration));
        }
        $nextRevision = $currentRevision + 1;
        $nextGeneration = $currentGeneration + 1;
        if ($stored) {
            $statement = $db->prepare('UPDATE user_progress SET progress_json = :progress_json, revision = :revision, generation = :generation, updated_at = UTC_TIMESTAMP(6) WHERE user_uuid = :user_uuid');
        } else {
            $statement = $db->prepare('INSERT INTO user_progress (user_uuid, progress_json, revision, generation) VALUES (:user_uuid, :progress_json, :revision, :generation)');
        }
        $statement->execute(array(':user_uuid' => $user['uuid'], ':progress_json' => $defaultProgress, ':revision' => $nextRevision, ':generation' => $nextGeneration));
        $db->commit();
        json_response(200, array('progress' => json_decode($defaultProgress, true), 'revision' => $nextRevision, 'generation' => $nextGeneration));
    }

    if ($action === 'login') {
        $login = normalized_login(isset($payload['login']) ? $payload['login'] : null);
        $password = isset($payload['password']) ? $payload['password'] : null;
        if ($login === null || !valid_password($password)) {
            json_response(401, array('error' => 'Неверный логин или пароль.'));
        }
        if (login_is_rate_limited($db, $login)) {
            header('Retry-After: 900');
            json_response(429, array('error' => 'Слишком много попыток. Повтори через 15 минут.'));
        }
        $statement = $db->prepare(
            'SELECT uuid, login, password_hash, status FROM users WHERE login = :login LIMIT 1'
        );
        $statement->execute(array(':login' => $login));
        $user = $statement->fetch();
        if (!$user || !password_verify($password, $user['password_hash'])) {
            $attempts = record_failed_login($db, $login);
            if ($attempts > 5) {
                header('Retry-After: 900');
                json_response(429, array('error' => 'Слишком много попыток. Повтори через 15 минут.'));
            }
            json_response(401, array('error' => 'Неверный логин или пароль.'));
        }
        if ($user['status'] !== 'active') {
            json_response(403, array('error' => 'Учётная запись сейчас недоступна.'));
        }

        clear_failed_logins($db, $login);
        start_secure_session();
        session_regenerate_id(true);
        $_SESSION['user_uuid'] = $user['uuid'];
        $_SESSION['user_login'] = $user['login'];
        json_response(200, array(
            'uuid' => $user['uuid'],
            'login' => $user['login'],
            'status' => $user['status'],
            'full_access' => user_has_full_access($db, $user['uuid']),
        ));
    }

    json_response(404, array('error' => 'Неизвестное действие API.'));
} catch (Throwable $error) {
    if (isset($db) && $db instanceof PDO && $db->inTransaction()) {
        $db->rollBack();
    }
    error_log('Tipotop API error: ' . $error->getMessage());
    json_response(500, array('error' => 'Внутренняя ошибка сервера.'));
}
