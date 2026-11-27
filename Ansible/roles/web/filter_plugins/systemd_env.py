"""Quote values for a systemd EnvironmentFile assignment."""


_DOUBLE_QUOTED_ESCAPES = str.maketrans({
    "\\": "\\\\",
    '"': '\\"',
    "$": "\\$",
    "`": "\\`",
})


def systemd_env_quote(value):
    return '"' + value.translate(_DOUBLE_QUOTED_ESCAPES) + '"'


class FilterModule:
    def filters(self):
        return {"dr_systemd_env_quote": systemd_env_quote}
