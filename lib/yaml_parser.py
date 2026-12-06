def load_config_yaml(filepath):
    """
    Lightweight, memory-efficient YAML parser with support for 
    multi-level nested config blocks and channels.
    """
    config_data = {}
    current_section = None
    config_stack = []
    
    current_channel = None
    current_state = None
    
    with open(filepath, 'r') as f:
        for line in f:
            stripped = line.strip()
            # Ignore empty lines and comments
            if not stripped or stripped.startswith('#'):
                continue
            
            # Determine top-level sections
            if not line.startswith(' ') and stripped.endswith(':'):
                current_section = stripped[:-1]
                if current_section == 'config':
                    config_data['config'] = {}
                    config_stack = [(0, config_data['config'])]
                else:
                    config_data[current_section] = []
                current_channel = None
                current_state = None
                continue
            
            if current_section == 'config':
                indent = len(line) - len(line.lstrip(' '))
                
                # Pop stack items that have greater or equal indentation
                while len(config_stack) > 1 and config_stack[-1][0] >= indent:
                    config_stack.pop()
                
                if ':' in stripped:
                    parts = stripped.split(':', 1)
                    key = parts[0].strip()
                    val_str = parts[1].strip()
                    
                    current_dict = config_stack[-1][1]
                    
                    if val_str == '':
                        # Nested dictionary container (like can: or enable_pin:)
                        new_dict = {}
                        current_dict[key] = new_dict
                        config_stack.append((indent, new_dict))
                    else:
                        current_dict[key] = parse_value(val_str)
                        
            elif current_section == 'channels':
                if stripped.startswith('- channel:'):
                    val = parse_value(stripped.split(':', 1)[1])
                    current_channel = {'channel': val, 'states': []}
                    config_data['channels'].append(current_channel)
                    current_state = None
                elif current_channel is not None:
                    if stripped.startswith('instant:'):
                        current_channel['instant'] = parse_value(stripped.split(':', 1)[1])
                    elif stripped.startswith('- value_pwm:'):
                        val = parse_value(stripped.split(':', 1)[1])
                        current_state = {'value_pwm': val}
                        current_channel['states'].append(current_state)
                    elif current_state is not None and ':' in stripped:
                        parts = stripped.split(':', 1)
                        key = parts[0].strip().lstrip('- ')
                        val = parse_value(parts[1])
                        current_state[key] = val

    return config_data


def parse_value(val_str):
    """Helper function to coerce string values into correct Python types."""
    val_str = val_str.strip()
    if not val_str:
        return None
    if val_str.lower() == 'true':
        return True
    if val_str.lower() == 'false':
        return False
    
    # Handle bracketed lists like event_on: [...]
    if val_str.startswith('[') and val_str.endswith(']'):
        inner = val_str[1:-1].strip()
        if not inner:
            return []
        items = []
        for item in inner.split(','):
            item = item.strip()
            if (item.startswith('"') and item.endswith('"')) or (item.startswith("'") and item.endswith("'")):
                items.append(item[1:-1])
            elif item.isdigit():
                items.append(int(item))
            else:
                items.append(item)
        return items
        
    # Handle numbers
    try:
        if '.' in val_str:
            return float(val_str)
        return int(val_str)
    except ValueError:
        if (val_str.startswith('"') and val_str.endswith('"')) or (val_str.startswith("'") and val_str.endswith("'")):
            return val_str[1:-1]
        return val_str