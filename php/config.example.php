<?php
/* Copy to config.local.php on the server, fill it in, and keep it outside Git. */
return array(
    'dsn' => 'mysql:host=127.0.0.1;port=3306;dbname=tipotop;charset=utf8mb4',
    'user' => 'tipotop_app',
    'password' => 'REPLACE_WITH_A_SECRET_FROM_THE_VAULT',
    'environment' => 'production',
);
