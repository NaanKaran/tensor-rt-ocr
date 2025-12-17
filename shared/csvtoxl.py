"""
CSV to Excel conversion module - Parses OCR text into structured voter data
"""
import re
import pandas as pd


def parse_voter_data(text_line):
    """
    Parse a single line of voter data and extract structured information
    """
    # Initialize dictionary with empty values
    data = {
        'serial_no': '',
        'voter_id': '',
        'name': '',
        'relation_type': '',
        'relation_name': '',
        'house_no': '',
        'age': '',
        'gender': '',
        'photo': '',
        'status': '',
    }

    original_line = text_line.strip()

    # Detect DELETED vs ACTIVE
    if re.match(r'^\s*S\s+DELETED\s+', text_line, flags=re.IGNORECASE):
        data['status'] = 'DELETED'
        text_line = re.sub(r'^\s*S\s+DELETED\s+', '', text_line, flags=re.IGNORECASE).strip()
    else:
        data['status'] = 'ACTIVE'

    # Extract serial number - should be 1-3 digits at the very beginning
    # Use a more specific pattern to get the FIRST set of 1-3 digits before the voter ID
    serial_match = re.match(r'^(\d{1,3})\s+', text_line.strip())

    if serial_match:
        data['serial_no'] = serial_match.group(1)
        text_line = text_line[serial_match.end():].strip()

    # Remove any stray single/double digit numbers that appear before the voter ID
    # This handles cases like "2 AYR2697050" where 2 is unwanted
    text_line = re.sub(r'^(\d{1,2})\s+(?=[A-Z]{3,}\d{7,})', '', text_line).strip()

    # Extract voter ID - should be 3+ uppercase letters followed by 7+ digits
    if 'Name' in text_line:
        before_name = text_line.split('Name')[0]
        voter_id_match = re.search(r'\b([A-Z]{3,}\d{7,})\b', before_name)
        if voter_id_match:
            data['voter_id'] = voter_id_match.group(1)

    # Extract Name
    if 'Name' in text_line:
        name_parts = text_line.split('Name', 1)
        if len(name_parts) > 1:
            after_name = re.sub(r'^[\s:]*', '', name_parts[1])
            relation_keywords = ['Father Name', 'Mother Name', 'Husband Name', 'Wife Name',
                                 'Son Name', 'Daughter Name', 'Other']
            name_value = after_name
            for keyword in relation_keywords:
                if keyword in after_name:
                    name_value = after_name.split(keyword)[0].strip()
                    break
            data['name'] = name_value.strip()

    # Extract relation type and name
    relation_keywords = ['Father Name', 'Mother Name', 'Husband Name', 'Wife Name',
                         'Son Name', 'Daughter Name', 'Other']
    for keyword in relation_keywords:
        if keyword in text_line:
            data['relation_type'] = keyword.replace(' Name', '').strip()
            parts = text_line.split(keyword, 1)
            if len(parts) > 1:
                after_relation = re.sub(r'^[\s:]*', '', parts[1])
                if 'House' in after_relation:
                    relation_name = after_relation.split('House')[0].strip()
                elif 'Photo' in after_relation:
                    relation_name = after_relation.split('Photo')[0].strip()
                else:
                    relation_name = after_relation.strip()
                data['relation_name'] = relation_name
            break

    # Extract house number
    house_match = re.search(r'House Number\s*:?\s*([^P]+?)(?=Photo|$)', text_line)
    if house_match:
        house_no = re.sub(r'^NO\s*', '', house_match.group(1).strip())
        data['house_no'] = house_no

    # Extract age
    age_match = re.search(r'Age\s*:?\s*(\d+)', text_line)
    if age_match:
        data['age'] = age_match.group(1)

    # Extract gender
    gender_match = re.search(r'Gender\s*:?\s*(Male|Female)', text_line, re.IGNORECASE)
    if gender_match:
        data['gender'] = gender_match.group(1)

    # Extract photo availability
    photo_match = re.search(r'Photo.*?(Available|Not Available)', text_line, re.IGNORECASE)
    if photo_match:
        data['photo'] = photo_match.group(1)
    elif 'Available' in text_line:
        data['photo'] = 'Available'

    return data


def convert_csv_to_excel(text_line_list):
    """
    Convert list of OCR text lines to structured DataFrame with voter data

    Args:
        text_line_list: List of OCR text strings

    Returns:
        pandas DataFrame with structured voter data
    """
    try:
        valid_lines = []
        for line in text_line_list:
            line = line.strip()
            if line and not line.lower().startswith('serial'):
                valid_lines.append(line)

        parsed_data = []
        for line_num, line in enumerate(valid_lines, 1):
            line = line.strip()
            if line:
                record_pattern = r'((?:S\s+DELETED\s+)?(\d{1,3})\s+(?:\d+\s+)?([A-Z]{3,}\d{7,})[^0-9A-Z]*Name.*?)(?=(?:S\s+DELETED\s+)?\d{1,3}\s+(?:\d+\s+)?[A-Z]{3,}\d{7,}|$)'

                # Find all matches
                matches = re.findall(record_pattern, line, flags=re.IGNORECASE)

                if matches:
                    # matches is now a list of tuples: (full_match, serial_no, voter_id)
                    records = [match[0] for match in matches]
                else:
                    # Fallback: split by pattern allowing optional digits between serial_no and voter_id
                    records = re.split(r'(?=(?:S\s+DELETED\s+)?\d{1,3}\s+(?:\d+\s+)?[A-Z]{3,}\d{7,})', line, flags=re.IGNORECASE)
                    records = [r.strip() for r in records if r.strip() and len(r.strip()) > 10]

                for record_num, record in enumerate(records):
                    record = record.strip()
                    if record and len(record) > 10:  # Filter out very short fragments
                        data = parse_voter_data(record)

                        if data['voter_id']:
                            parsed_data.append(data)

        # Create DataFrame
        df = pd.DataFrame(parsed_data)

        if not df.empty and 'voter_id' in df.columns:
            # Add original index to preserve order
            df['original_order'] = range(len(df))

            # Custom deduplication: prefer DELETED status over ACTIVE
            df_sorted = df.sort_values(['voter_id', 'status'], ascending=[True, True])
            df_deduplicated = df_sorted.drop_duplicates(subset=['voter_id'], keep='last')

            # Restore original order
            df = df_deduplicated.sort_values('original_order').drop('original_order', axis=1)

        # Ensure all columns are present in correct order (status as last column)
        columns = ['serial_no', 'voter_id', 'name', 'relation_type', 'relation_name',
                  'house_no', 'age', 'gender', 'photo', 'status']
        df = df.reindex(columns=columns, fill_value='')

        return df

    except Exception as e:
        print(f"Error in convert_csv_to_excel: {str(e)}")
        return pd.DataFrame()
