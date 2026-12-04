"""Read indexed hash fields without guessing raw-file/content equivalence."""
import re

HASH_FIELDS = ("metadata.hash", "metadata.file_hash")
SHA256 = re.compile(r"[0-9a-f]{64}")


def metadata_hash_values(metadata):
    if not isinstance(metadata, dict):
        return {}
    values = {field: metadata[field.split(".")[1]] for field in HASH_FIELDS
              if metadata.get(field.split(".")[1]) is not None}
    return {field: value for field, value in values.items()
            if isinstance(value, str) and SHA256.fullmatch(value)}


def binding_hash_fields(binding):
    fields = binding.get("hash_fields")
    bound = tuple(field for field in HASH_FIELDS if field in binding.get("match", {}))
    if fields is None:  # Existing version-2 manifests stored only match fields.
        fields = bound
    if (not isinstance(fields, (list, tuple)) or not fields
            or any(not isinstance(field, str) or field not in HASH_FIELDS for field in fields)
            or len(set(fields)) != len(fields) or any(field not in fields for field in bound)):
        raise ValueError("Supply supported indexed hash fields in the Qdrant mapping")
    return tuple(fields)
