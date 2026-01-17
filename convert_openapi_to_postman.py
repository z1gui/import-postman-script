import argparse
import json
import os
from urllib.parse import urlparse


def resolve_ref(ref, components, seen):
    if not ref.startswith("#/components/"):
        return None
    if ref in seen:
        return None
    seen.add(ref)
    parts = ref.lstrip("#/").split("/")
    data = components
    for part in parts[1:]:
        data = data.get(part)
        if data is None:
            return None
    if "$ref" in data:
        return resolve_ref(data["$ref"], components, seen)
    return data


def example_from_schema(schema, components, seen=None):
    if seen is None:
        seen = set()
    if schema is None:
        return None
    if "$ref" in schema:
        resolved = resolve_ref(schema["$ref"], components, seen)
        if resolved is None:
            return None
        return example_from_schema(resolved, components, seen)
    if "example" in schema:
        return schema["example"]
    if "enum" in schema and schema["enum"]:
        return schema["enum"][0]
    if "default" in schema:
        return schema["default"]
    schema_type = schema.get("type")
    if schema_type == "object":
        props = schema.get("properties", {})
        return {k: example_from_schema(v, components, seen.copy()) for k, v in props.items()}
    if schema_type == "array":
        item = example_from_schema(schema.get("items", {}), components, seen.copy())
        return [] if item is None else [item]
    if schema_type == "integer":
        return 0
    if schema_type == "number":
        return 0
    if schema_type == "boolean":
        return False
    return "string"


def example_from_media(media):
    if "example" in media:
        return media["example"] if media["example"] != "" else None
    examples = media.get("examples") or {}
    for _, item in examples.items():
        if isinstance(item, dict) and "value" in item:
            return item["value"] if item["value"] != "" else None
    return None


def example_from_request_body(request_body):
    if "example" in request_body:
        return request_body["example"] if request_body["example"] != "" else None
    examples = request_body.get("examples") or {}
    for _, item in examples.items():
        if isinstance(item, dict) and "value" in item:
            return item["value"] if item["value"] != "" else None
    return None


def build_url(raw, query_params):
    url_obj = {"raw": raw}
    if query_params:
        url_obj["query"] = query_params
    parsed = urlparse(raw)
    if parsed.scheme and parsed.netloc:
        url_obj["protocol"] = parsed.scheme
        url_obj["host"] = parsed.netloc.split(".")
        path_parts = [p for p in parsed.path.split("/") if p]
        if path_parts:
            url_obj["path"] = path_parts
    return url_obj


def build_form_items(schema, components):
    if not schema:
        return []
    example = example_from_schema(schema, components)
    if isinstance(example, dict):
        return [{"key": k, "value": "" if v is None else v} for k, v in example.items()]
    return []


def item_signature(item):
    req = item.get("request", {})
    url = req.get("url", {})
    raw = url.get("raw", "")
    method = req.get("method", "")
    return method + " " + raw


def add_item_to_tree(root, path_parts, item):
    if not path_parts:
        items = root.setdefault("_items", [])
        sigs = root.setdefault("_sigs", set())
        sig = item_signature(item)
        if sig in sigs:
            return
        sigs.add(sig)
        items.append(item)
        return
    head = path_parts[0]
    node = root.setdefault(head, {})
    add_item_to_tree(node, path_parts[1:], item)


def tree_to_folders(node):
    items = []
    leaf_items = node.get("_items", [])
    items.extend(leaf_items)
    for name, child in node.items():
        if name in ("_items", "_sigs"):
            continue
        items.append({"name": name, "item": tree_to_folders(child)})
    return items


def to_postman_collection(openapi, base_var_name):
    info = openapi.get("info", {})
    name = info.get("title", "OpenAPI")
    components = openapi.get("components", {})
    base_url = ""
    servers = openapi.get("servers") or []
    if servers:
        base_url = servers[0].get("url") or ""

    collection = {
        "info": {
            "name": name,
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "item": [],
        "variable": [{"key": base_var_name, "value": base_url}],
    }

    tag_tree = {}

    for path, methods in openapi.get("paths", {}).items():
        for method, op in methods.items():
            if method.startswith("x-"):
                continue
            op_tags = op.get("tags") or ["default"]
            summary = op.get("summary") or op.get("operationId") or f"{method.upper()} {path}"
            description = op.get("description") or ""

            if path.startswith("http://") or path.startswith("https://"):
                raw_url = path
            elif path.startswith("/"):
                raw_url = "{{" + base_var_name + "}}" + path
            else:
                raw_url = "http://" + path

            headers = []
            query_params = []

            parameters = []
            if "parameters" in methods:
                parameters.extend(methods.get("parameters") or [])
            parameters.extend(op.get("parameters") or [])

            for param in parameters:
                schema = param.get("schema", {})
                if "example" in param:
                    value = param.get("example")
                elif "examples" in param and param["examples"]:
                    ex = next(iter(param["examples"].values()))
                    value = ex.get("value", "") if isinstance(ex, dict) else ex
                else:
                    value = example_from_schema(schema, components) if schema else ""
                if param.get("in") == "query":
                    query_params.append({"key": param.get("name", ""), "value": value})
                elif param.get("in") == "header":
                    headers.append({"key": param.get("name", ""), "value": value})
                elif param.get("in") == "path":
                    placeholder = "{" + param.get("name", "") + "}"
                    if placeholder in raw_url:
                        raw_url = raw_url.replace(placeholder, "{{" + param.get("name", "") + "}}")

            body = None
            request_body = op.get("requestBody") or {}
            if "$ref" in request_body:
                resolved = resolve_ref(request_body["$ref"], components, set())
                if resolved:
                    request_body = resolved
            content = request_body.get("content") or {}
            if content:
                if "application/json" in content:
                    media_type = "application/json"
                    media = content[media_type]
                else:
                    media_type, media = next(iter(content.items()))
                headers.append({"key": "Content-Type", "value": media_type})
                schema = media.get("schema", {})
                if media_type in ("multipart/form-data", "application/x-www-form-urlencoded"):
                    body = {
                        "mode": "formdata" if media_type == "multipart/form-data" else "urlencoded",
                        "formdata" if media_type == "multipart/form-data" else "urlencoded": build_form_items(schema, components),
                    }
                else:
                    example = example_from_media(media)
                    if example is None:
                        example = example_from_schema(schema, components)
                    if example is None:
                        example = {}
                    if isinstance(example, str):
                        raw_body = example
                    else:
                        raw_body = json.dumps(example, ensure_ascii=False, indent=2)
                    body = {"mode": "raw", "raw": raw_body}
            elif request_body:
                example = example_from_request_body(request_body)
                if example is None:
                    example = {}
                if isinstance(example, str):
                    raw_body = example
                else:
                    raw_body = json.dumps(example, ensure_ascii=False, indent=2)
                headers.append({"key": "Content-Type", "value": "application/json"})
                body = {"mode": "raw", "raw": raw_body}

            request = {
                "method": method.upper(),
                "header": headers,
                "url": build_url(raw_url, query_params),
            }
            if body is not None:
                request["body"] = body
            elif method.upper() in ("POST", "PUT", "PATCH"):
                # Some specs omit requestBody; use an empty JSON body to avoid missing payloads.
                headers.append({"key": "Content-Type", "value": "application/json"})
                request["body"] = {"mode": "raw", "raw": "{}"}

            item = {"name": summary, "request": request, "response": []}
            if description:
                item["description"] = description

            for tag in op_tags:
                parts = [p for p in tag.split("/") if p]
                add_item_to_tree(tag_tree, parts, item)

    collection["item"] = tree_to_folders(tag_tree)

    return collection


def main():
    parser = argparse.ArgumentParser(description="Convert OpenAPI 3.x JSON to a single Postman collection.")
    parser.add_argument(
        "-i",
        "--input-dir",
        default=".",
        help="Directory containing OpenAPI JSON files (default: current directory)",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="combined.postman_collection.json",
        help="Output Postman collection filename",
    )
    args = parser.parse_args()

    openapi_files = []
    for filename in os.listdir(args.input_dir):
        if not filename.endswith(".json"):
            continue
        path = os.path.join(args.input_dir, filename)
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not data.get("openapi", "").startswith("3"):
            continue
        openapi_files.append((filename, data))

    if not openapi_files:
        print("no OpenAPI 3.x json files found")
        return

    combined = {
        "info": {
            "name": "Combined OpenAPI",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "item": [],
        "variable": [],
    }

    folder_map = {}

    for filename, data in openapi_files:
        base_var_name = "baseUrl_" + os.path.splitext(filename)[0]
        collection = to_postman_collection(data, base_var_name)
        folder_name = collection["info"]["name"] or filename
        folder = folder_map.setdefault(folder_name, {})
        # Convert folder list back to tree and merge to keep multi-level tag structure.
        def list_to_tree(items, node):
            for entry in items:
                if "request" in entry:
                    node.setdefault("_items", [])
                    node.setdefault("_sigs", set())
                    sig = item_signature(entry)
                    if sig in node["_sigs"]:
                        continue
                    node["_sigs"].add(sig)
                    node["_items"].append(entry)
                else:
                    child = node.setdefault(entry["name"], {})
                    list_to_tree(entry.get("item", []), child)
        list_to_tree(collection["item"], folder)
        combined["variable"].extend(collection.get("variable", []))

    for folder_name, tag_tree in folder_map.items():
        combined["item"].append({"name": folder_name, "item": tree_to_folders(tag_tree)})

    out_name = args.output
    with open(out_name, "w", encoding="utf-8") as f:
        json.dump(combined, f, ensure_ascii=False, indent=2)
    print(f"wrote {out_name}")


if __name__ == "__main__":
    main()
