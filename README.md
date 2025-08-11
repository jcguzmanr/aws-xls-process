## AWS XLS Processor

Función AWS Lambda expuesta vía Function URL para leer archivos `.xlsx`, `.xls` y `.csv`, devolver las primeras N columnas en texto y metadatos. Soporta origen vía URL pública `http(s)` o `s3://bucket/key`. Por simplicidad siempre lee la primera hoja en archivos Excel.

### Endpoint

- Function URL (actual): `https://lb2aa6qreklp6rvnmdrzpxd2x40yxoad.lambda-url.us-east-1.on.aws/`
- Autenticación: pública (AuthType `NONE`) con CORS `Access-Control-Allow-Origin: *`.

### Parámetros

Parámetros disponibles por querystring (GET) o body JSON (POST). Tipos entre paréntesis.

- `source` (string, requerido): Origen del archivo a procesar. Acepta:
  - `http(s)://...` archivo accesible públicamente o con permisos anónimos
  - `s3://bucket/key` objeto en S3 (el rol de la Lambda necesita permiso de lectura)
- `max_cols` (int, opcional, default: 20): Máximo de columnas a considerar desde la izquierda.
- `limit_rows` (int, opcional): Límite de filas a devolver (sin contar encabezados).
- `keep_empty_rows` (bool, opcional, default: false): Incluir filas vacías.
- `csv_delimiter` (string, opcional): Delimitador para CSV. Si no se envía, intenta autodetectar.
- `csv_encoding` (string, opcional, default: `utf-8-sig`).
- `meta` (bool, opcional, default: true): Incluir bloque `meta` en la respuesta.
- `normalize` (bool, opcional, default: false): Controla los encabezados de columnas.
  - `true`: normaliza (remueve tildes, quita espacios, mayúsculas, asegura unicidad)
  - `false`: conserva los encabezados tal cual el archivo; si está vacío se usa `COL_n`
- `format` (string, opcional, default: `kv`): Formato de salida de `data`.
  - `kv`: estructura estable por columnas `COL_01`, `COL_02`, ... cada una con `{ nombre_campo, valor_campo }`
  - `raw`: filas como objetos con keys iguales a los encabezados originales

Notas de comportamiento:
- Siempre lee la primera hoja en `.xlsx`/`.xls` (el parámetro `sheet` se ignora).
- En `.csv` la primera fila se considera encabezado.

### Ejemplos de uso

#### GET (querystring)

```
https://lb2aa6qreklp6rvnmdrzpxd2x40yxoad.lambda-url.us-east-1.on.aws/?source=https%3A%2F%2Fpeople.sc.fsu.edu%2F~jburkardt%2Fdata%2Fcsv%2Fairtravel.csv&max_cols=10&limit_rows=5&meta=1&format=kv
```

#### POST (JSON)

Header: `Content-Type: application/json`

```json
{
  "source": "https://people.sc.fsu.edu/~jburkardt/data/csv/airtravel.csv",
  "max_cols": 10,
  "limit_rows": 5,
  "keep_empty_rows": false,
  "meta": true,
  "normalize": false
}
```

#### Respuesta (ejemplo abreviado - format=kv)

```json
{
  "status": "ok",
  "message": "Leído 12 filas (5 devueltas), 10 columnas",
  "meta": {
    "file_type": "csv",
    "columns_used": ["Month", "1958", "1959", "1960", "COL_5"],
    "rows_total": 12,
    "rows_returned": 5
  },
  "data": [
    {
      "COL_01": {"nombre_campo": "Month", "valor_campo": "JAN"},
      "COL_02": {"nombre_campo": "1958", "valor_campo": "340"},
      "COL_03": {"nombre_campo": "1959", "valor_campo": "360"},
      "COL_04": {"nombre_campo": "1960", "valor_campo": "417"},
      "COL_05": {"nombre_campo": "", "valor_campo": ""}
    }
  ]
}
```

#### Respuesta (ejemplo abreviado - format=raw)

```json
{
  "status": "ok",
  "meta": {
    "columns_used": ["Nombre", "Correo", "Cargo"],
    "rows_returned": 1
  },
  "data": [
    {"Nombre": "ANA", "Correo": "ana@acme.com", "Cargo": "DATAROBOT"}
  ]
}
```

### Errores comunes

La API responde con HTTP 4xx/5xx y un JSON estructurado.

- `MISSING_SOURCE` (400): falta `source`.
- `FILE_NOT_FOUND` (400): ruta local inexistente (solo ejecución CLI).
- `SHEET_NOT_FOUND` (400): hoja solicitada inexistente (no aplica aquí porque siempre se usa la primera hoja, pero puede emerger internamente).
- `UNEXPECTED_ERROR` (500): error no controlado (incluye detalles básicos).

Ejemplo de error:

```json
{
  "status": "error",
  "error_code": "MISSING_SOURCE",
  "message": "Debe proporcionar el parámetro 'source'.",
  "details": {"expected": ["source"]}
}
```

### Integración con Bubble (API Connector)

1. Método: `POST`
2. URL: `https://lb2aa6qreklp6rvnmdrzpxd2x40yxoad.lambda-url.us-east-1.on.aws/`
3. Headers: `Content-Type: application/json`
4. Body type: `JSON`
5. Body (dummy): ver bloque de ejemplo POST.
6. Para GET, construir la URL con `source` URL-encoded y parámetros opcionales.

### S3 como origen (`s3://`)

- Usa `s3://mi-bucket/ruta/archivo.xlsx` en `source`.
- El rol de la Lambda incluye `AmazonS3ReadOnlyAccess` (lectura). Si necesitas un bucket restringido, agrega una política más específica.

### Despliegue

Requisitos: `awscli v2`, `python3`, `pip`.

```bash
chmod +x deploy.sh
# Configura tus credenciales en el entorno o con `aws configure`
export AWS_ACCESS_KEY_ID=XXXX
export AWS_SECRET_ACCESS_KEY=YYYY
export AWS_DEFAULT_REGION=us-east-1

./deploy.sh
```

Variables de entorno soportadas por `deploy.sh`:

- `FUNCTION_NAME` (default: `xls-webhook-processor`)
- `ROLE_NAME` (default: `xls-webhook-processor-role`)
- `RUNTIME` (default: `python3.11`)
- `ARCH` (default: `arm64`)
- `TIMEOUT` (default: `60`)
- `MEMORY` (default: `512`)
- `REGION` (default: `us-east-1`)

El script:
- Instala dependencias de `requirements.txt` en un directorio temporal.
- Empaqueta `lambda_function.py` y `process_xls.py` en un zip.
- Crea/actualiza la función Lambda e IAM Role si no existen.
- Crea la Function URL pública con permisos para invocación anónima.

### Seguridad

- Actualmente la Function URL es pública. Para restringir acceso:
  - Cambia Function URL a `AuthType=AWS_IAM` y quita el permiso público (`lambda:InvokeFunctionUrl`).
  - Alternativamente, pon la función detrás de API Gateway con API Key, IAM o Cognito.

### Límites y consideraciones

- Tamaño/tiempo depende de `MEMORY` y `TIMEOUT` de la Lambda. Por defecto 512 MB / 60 s.
- `.xls` usa `xlrd==1.2.0` (compatibilidad con formato antiguo). `.xlsx` usa `openpyxl`.
- Para archivos muy grandes, considera procesar por lotes o usar S3 + Step Functions.

### CLI local (opcional)

También puedes ejecutar el script localmente:

```bash
python3 process_xls.py "https://people.sc.fsu.edu/~jburkardt/data/csv/airtravel.csv" --max-cols 10 --limit-rows 5 --meta
```


