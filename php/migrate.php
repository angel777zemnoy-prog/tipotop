<?php
/* Run from the command line: php php/migrate.php */
if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    header('Content-Type: text/plain; charset=utf-8');
    exit("Forbidden\n");
}

require __DIR__ . '/bootstrap.php';

try {
    $db = database();
    $db->exec(
        "CREATE TABLE IF NOT EXISTS users (
            uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_general_ci PRIMARY KEY,
            login VARCHAR(10) CHARACTER SET ascii COLLATE ascii_general_ci NOT NULL UNIQUE,
            password_hash VARCHAR(255) NOT NULL,
            status VARCHAR(32) NOT NULL DEFAULT 'active',
            created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
            updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)
        )"
    );
    $db->exec(
        "CREATE TABLE IF NOT EXISTS login_rate_limits (
            attempt_key CHAR(64) PRIMARY KEY,
            attempts SMALLINT UNSIGNED NOT NULL,
            window_started_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
        )"
    );
    $db->exec(
        "CREATE TABLE IF NOT EXISTS user_progress (
            user_uuid CHAR(36) CHARACTER SET ascii COLLATE ascii_general_ci PRIMARY KEY,
            progress_json JSON NOT NULL,
            revision BIGINT UNSIGNED NOT NULL DEFAULT 0,
            generation BIGINT UNSIGNED NOT NULL DEFAULT 0,
            updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
            CONSTRAINT user_progress_user_fk FOREIGN KEY (user_uuid) REFERENCES users (uuid) ON DELETE CASCADE
        )"
    );
    $db->exec(
        "CREATE TABLE IF NOT EXISTS user_code (
            code CHAR(9) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
            user_id CHAR(36) CHARACTER SET ascii COLLATE ascii_general_ci NULL,
            active BOOLEAN NOT NULL DEFAULT FALSE,
            used BOOLEAN NOT NULL DEFAULT FALSE,
            CONSTRAINT user_code_user_fk FOREIGN KEY (user_id) REFERENCES users (uuid) ON DELETE SET NULL
        )"
    );
    $codeCount = (int) $db->query('SELECT COUNT(*) FROM user_code')->fetchColumn();
    if ($codeCount > 1000) {
        throw new RuntimeException('user_code contains more than the approved 1000 records.');
    }
    $insertCode = $db->prepare(
        'INSERT IGNORE INTO user_code (code, user_id, active, used) VALUES (:code, NULL, FALSE, FALSE)'
    );
    while ($codeCount < 1000) {
        $code = sprintf('%04d-%04d', random_int(0, 9999), random_int(0, 9999));
        $insertCode->execute(array(':code' => $code));
        if ($insertCode->rowCount() === 1) {
            $codeCount++;
        }
    }
    $tableCheck = $db->prepare(
        'SELECT table_name FROM information_schema.tables
         WHERE table_schema = DATABASE() AND table_name = :table_name LIMIT 1'
    );
    foreach (array('users', 'login_rate_limits', 'user_progress', 'user_code') as $table) {
        $tableCheck->execute(array(':table_name' => $table));
        if ($tableCheck->fetchColumn() === false) {
            throw new RuntimeException('Required table is missing after migration: ' . $table);
        }
    }
    echo "Database migration completed.\n";
} catch (Throwable $error) {
    fwrite(STDERR, "Migration failed: " . $error->getMessage() . "\n");
    exit(1);
}
