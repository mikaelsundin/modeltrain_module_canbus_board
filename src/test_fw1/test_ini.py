import time

def parse_value(value):
    value = value.strip()

    # Array
    if "," in value:
        return [x.strip() for x in value.split(",") if x.strip()]

    # Boolean
    if value.lower() == "true":
        return True

    if value.lower() == "false":
        return False

    # Integer
    try:
        return int(value)
    except ValueError:
        pass

    return value


def load_ini(filename):
    data = {}
    section = None

    multiline_key = None
    multiline_value = ""

    with open(filename, "r") as f:

        for raw_line in f:

            # Keep indentation
            line = raw_line.rstrip("\r\n")
            stripped = line.strip()

            # Skip comments and blanks
            if not stripped:
                continue

            if stripped.startswith("#") or stripped.startswith(";"):
                continue

            # Currently collecting multiline value
            if multiline_key is not None:

                is_new_section = (
                    stripped.startswith("[")
                    and stripped.endswith("]")
                )

                is_new_key = (
                    "=" in stripped
                    and not line.startswith((" ", "\t"))
                )

                if is_new_section or is_new_key:

                    data[section][multiline_key] = parse_value(
                        multiline_value
                    )

                    multiline_key = None
                    multiline_value = ""

                else:
                    multiline_value += stripped
                    continue

            # Section
            if stripped.startswith("[") and stripped.endswith("]"):
                section = stripped[1:-1]
                data[section] = {}
                continue

            # Key=value
            if "=" in stripped and section is not None:

                key, value = stripped.split("=", 1)

                key = key.strip()
                value = value.strip()

                # Start multiline array if value ends with comma
                if value.endswith(","):
                    multiline_key = key
                    multiline_value = value
                else:
                    data[section][key] = parse_value(value)

    # Flush final multiline value
    if multiline_key is not None:
        data[section][multiline_key] = parse_value(multiline_value)

    return data

    
start = time.monotonic()
cfg = load_ini("cnf/806599e2d402.ini")
end = time.monotonic()

#print(cfg)
print()
print(cfg["ch0"])
print()
print(cfg["ch0.0"])
print()
print(cfg["ch0.1"])
print()


print(f"Elapsed {(end-start)*1000} ms")

