# OpenAPI to Postman (Single Collection)

Convert one or more OpenAPI 3.x JSON files into a single Postman v2.1 collection.

## Usage

```bash
python3 convert_openapi_to_postman.py -i . -o combined.postman_collection.json
```

Options:
- `-i`, `--input-dir`: Directory containing OpenAPI JSON files (default: current directory)
- `-o`, `--output`: Output Postman collection filename

## Notes

- The script only reads local files and does not upload or send data anywhere.
- Tags with `/` are converted into nested folders (e.g., `江苏网投/高德地图`).
- Request bodies use `example`/`examples` when present; otherwise, a schema-based example is generated.
