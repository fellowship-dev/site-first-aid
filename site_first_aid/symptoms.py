"""What known error texts mean. Shared by the outside and the inside check."""
import re

# (code, pattern, what it means, next step)
MESSAGES = [
    ("database", r"Error establishing a database connection|Error al establecer una conexi[oó]n con la base de datos",
     "WordPress cannot reach its database.",
     "Compare the database name, user, password and host in wp-config.php with the hosting panel, and ask the "
     "host whether the database server is running."),
    ("maintenance", r"Briefly unavailable for scheduled maintenance|No disponible por mantenimiento programado",
     "The site is in WordPress maintenance mode.",
     "If no update is running, the .maintenance file was left behind. The inside check reads it."),
    ("mysql_extension", r"PHP installation appears to be missing the MySQL extension",
     "PHP runs without its MySQL part, often after a PHP change at the host.",
     "Switch on mysqli for this PHP version in the hosting panel."),
    ("composer_platform", r"Composer detected issues in your platform",
     "A plugin or theme needs a different PHP version than the one the server runs.",
     "The inside check shows which one."),
    ("critical", r"There has been a critical error on (?:this|your) website|The site is experiencing technical difficulties"
                 r"|(?:Ha habido|Hubo|Se ha producido) un error cr[ií]tico en (?:esta|este|tu|su|el|la) (?:p[aá]gina|sitio|web)",
     "WordPress stopped on a fatal PHP error and hides the details.",
     "Read wp-content/debug.log or error_log. The inside check does that."),
]
PHP_ERROR = re.compile(r"\b(Fatal error|Parse error|Catchable fatal error|Recoverable fatal error|Warning|Notice|"
                       r"Deprecated|Strict Standards)\s*:\s+(.{3,600}?)\s+in\s+(\S+?\.php\S*?)"
                       r"(?:\s+on\s+line\s+|:)(\d+)", re.S)
FATAL = ("Fatal error", "Parse error", "Catchable fatal error", "Recoverable fatal error")

REMOVED = {"create_function": "8.0", "each": "8.0", "get_magic_quotes_gpc": "8.0", "money_format": "8.0",
           "get_magic_quotes_runtime": "8.0", "ereg": "7.0", "eregi": "7.0", "ereg_replace": "7.0", "split": "7.0",
           "mysql_connect": "7.0", "mysql_query": "7.0", "set_magic_quotes_runtime": "7.0", "mcrypt_encrypt": "7.2"}
ADDED = {"array_is_list": "8.1", "enum_exists": "8.1", "str_contains": "8.0", "str_starts_with": "8.0",
         "str_ends_with": "8.0", "get_debug_type": "8.0", "json_validate": "8.3", "mb_str_pad": "8.3",
         "array_find": "8.4", "array_any": "8.4", "array_key_first": "7.3", "is_countable": "7.3"}


# Parts of PHP itself that a host can leave out. Missing ones are no fault of the plugin's files.
PARTS = [(r"mysqli(?:_\w+)?", "mysqli"), (r"mb_\w+", "mbstring"), (r"curl_\w+", "curl"), (r"image(?:create|jpeg|png|webp|copy|scale)\w*", "gd"),
         (r"simplexml_\w+|SimpleXMLElement", "simplexml"), (r"DOMDocument|XMLReader|XMLWriter", "dom/xml"),
         (r"ZipArchive", "zip"), (r"Imagick\w*", "imagick"), (r"SoapClient", "soap"), (r"iconv\w*", "iconv"),
         (r"ctype_\w+", "ctype"), (r"NumberFormatter|Collator|IntlDateFormatter", "intl"), (r"PDO", "pdo")]


def missing_part(name):
    return next((part for pattern, part in PARTS if re.fullmatch(pattern, name, re.I)), "")


def explain(message):
    """One plain sentence about a PHP error message, or an empty string."""
    m = re.search(r"undefined function (?:[\w\\]*\\)?(\w+)\(", message)
    if m:
        name = m.group(1).lower()
        if name in REMOVED:
            return f"The code uses {name}(), which PHP {REMOVED[name]} removed. The code is older than the server's PHP."
        if name in ADDED:
            return f"The code uses {name}(), which exists only from PHP {ADDED[name]} on."
        if missing_part(name):
            return f"PHP runs without its {missing_part(name)} extension. Switch it on in the hosting panel."
        return "The code calls a function that is not loaded. Often another plugin is switched off, or files are missing."
    m = re.search(r"Class [\"']\\?(\w+)[\"'] not found", message)
    if m and missing_part(m.group(1)):
        return f"PHP runs without its {missing_part(m.group(1))} extension. Switch it on in the hosting panel."
    for pattern, text in (
        (r"Allowed memory size", "PHP ran out of memory."),
        (r"Composer detected issues|require a PHP version", "The code needs a different PHP version than the server runs."),
        (r"curly braces|Unparenthesized", "The code uses an old way of writing that PHP 8.0 no longer accepts."),
        (r"Cannot redeclare", "The same function is loaded twice: two copies of a plugin, or files of two versions mixed."),
        (r"Failed opening required|No such file", "A file is missing, often after an interrupted update."),
        (r"syntax error", "The file has a typing error, or its code is newer than the server's PHP."),
        (r"Class .* not found", "A part of the code is not loaded. Often files are missing or another plugin is switched off."),
        (r"Maximum execution time", "The page took longer than the server allows."),
    ):
        if re.search(pattern, message, re.S):
            return text
    return ""
