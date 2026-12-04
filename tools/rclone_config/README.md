# Configuraciones MQC2

Herramienta administrativa offline de cloud.masqelec.

Reutiliza la implementacion criptografica original
lib/chacha_pure.py del repositorio hermano
service.cloud.masqelec.

No modifica el algoritmo ni el formato MQC2.

## Claves

La clave original del dispositivo debe tener exactamente
32 bytes.

Se admite:

- Entrada oculta: 64 caracteres hexadecimales.
- Archivo hexadecimal: --key-file /ruta/clave.hex
- Archivo binario: --key-file /ruta/clave.bin
  --key-format binary

No se utilizan contrasenas arbitrarias ni se derivan
claves adicionales.

Los archivos de claves deben tener permisos 0600
y permanecer fuera de Git.

## Cifrar

    python3 tools/rclone_config/rclone_config.py encrypt \
        --input /ruta/privada/rclone.conf \
        --output /ruta/privada/rclone.conf.enc

## Verificar

    python3 tools/rclone_config/rclone_config.py verify \
        --input /ruta/rclone.conf.enc

## Descifrar

    python3 tools/rclone_config/rclone_config.py decrypt \
        --input /ruta/rclone.conf.enc \
        --output /ruta/privada/rclone.conf

Se conserva exactamente el contenido binario original.

Los archivos de salida se crean con permisos 0600
y nunca se sobrescriben.

Las configuraciones en claro deben permanecer
fuera de Git.

La herramienta no utiliza la red ni publica archivos.

## Dependencias

Python 3 y el repositorio hermano service.cloud.masqelec.

MASQELEC_ADDON_ROOT permite seleccionar otra ubicacion
compatible del codigo criptografico original.

No necesita xbmc ni Kodi.

## Pruebas

    python3 -m unittest discover \
        -s tools/rclone_config \
        -p 'test_rclone_config.py' -v
