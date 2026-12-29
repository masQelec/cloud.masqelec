# Continuidad del repositorio de datos Cloud — 29-12-2026

**Documento de coordinación en `master`, exclusivamente informativo.** No es rollout, manifiesto, paquete ni autorización. La rama activa `21` no debe alterarse por este documento. Antes del handoff se observó su referencia `40d719a81fa7ed1cda630b943bc03e5a52e6e4dd`; es mutable y no equivale al digest de un catálogo firmado. README histórico de noviembre describe `develop`/legacy; no usarlo como evidencia de estado operativo actual.

## Repositorios responsables

- [Cloud, código y handoff principal](https://github.com/masQelec/service.cloud.masqelec/blob/rc10-editorial-transaction/HANDOFF_2026-12-29.md), rama de candidato `rc10-editorial-transaction`, RC19 `60506b5a65f77398626e064c70a1f155e97d8b9e`.
- [EmuELEC, consumidor](https://github.com/masQelec/EmuELEC-Addon/blob/master/docs/HANDOFF_CLOUD_2026-12-29.md), 1.0.39 `d7ee6ddfaae58ee0cb82eaaed87de432b488e0e9`.
- [Skyscraper, productor editorial en Ubuntu](https://github.com/masQelec/skyscraper/blob/master/tools/HANDOFF_C13_2026-12-29.md), `cd94feeb2e0cdcfca5ef91cc3ce25cbf441fdbe8`.

Este repositorio es de distribución de datos/configuración, no del código del addon. MASTER produce STRM/catálogo; CLIENTES descargan y consumen. El addon controla actualizaciones, integridad, generación, claves de confianza, versiones y recuperación. Configuración de arranque, PVR/Tvheadend, biblioteca multimedia, firmware y credenciales cifradas tienen consumidores reales; no modificar automáticamente por trabajos de GamingCloud. El operador publica paquetes tras acreditación. No mezclar rama Git `master` con rol MASTER de equipo.

## Publicación editorial C13

Historial RC9–RC14 corrigió publicación agrupada y recuperación de fallos HTTP/422, transacciones, árboles/commits huérfanos y ACK. Los objetos son inmutables por hash; si ya existen y coinciden, no sustituir. Conflicto de contenido debe bloquear sin cambiar estado remoto. Usar agrupación y coordinador de escrituras, comprobar base actual, publicar manifiesto firmado/indicador de generación al final; no tratar commit parcial como activo. Conservar generación anterior autenticada, recursos referenciados/pins y journal; no borrar ni rebobinar rama para recuperar. Validar nueva generación antes de activar, consumidor no debe depender del estado intermedio del transporte.

R17-B (histórico, verificación física): revisión 15, generación `f7bdec348cac149f247f4daf82620f54d60829509f2036a2f5d2cc9f302ce73e`, 3489 juegos, 3480 con imagen, 3448 referencias/253929760 bytes, cero errores de comparación editorial. Ocho lotes históricos archivados. No confundirlos con los ocho **nuevos** lotes R26: 3435 juegos (3401 READY, 34 parciales), 9722 hashes únicos, 10271 referencias, 449373203 bytes únicos, 478954538 bytes físicos de staging. R26-N14-A1 PASS (exportador real), R26-N14-A2 pendiente (importador real aislado). No se ha publicado nuevo catálogo. Derechos de redistribución pendientes de acreditar para nueva entrega; validación técnica no otorga permiso de distribución. No subir imágenes/metadata nuevas a este repo hasta autorización y comprobación de inventario actual.

C13: `ready-v2.json` / `ack-v2.json`, por lote canónico de esquema 2, `generations/<sha>/editorial.json`, objetos `gaming/media/sha256/<prefix>/<sha>`. Validar identidad/revisión y generación firmada; preservar campos previos y parciales útiles. Una entrega a la vez con ACK exacto y verificación de catálogo activo; C13 no cambia identidad de recursos/ROM ni sustituye catálogo inventarial. Si cambia generación, reconciliar antes de publicar. Nunca escribir directamente usando el scraper, ni usar marcador de autorización para eludir controles.

## R30 y puertas de release

RC19 ZIP verificado en MASTER NG (SHA256 `0a264549cefbc78dd93badf5a53333e5a74ec16f611eb26f4d3d2b41e4b5d6ee`), backend activo, EmuELEC 1.0.39. No acredita RC19 instalado; instalación física, descargas USB, pausa/reanudación y NE pendientes. `gaming-download/1` privado, `navigation-admission/1` negociado; piloto desactivado por defecto. Manifiestos privados de descargas firmados por MASTER, no subir claves, credenciales, ROMs ni datos de usuario. Distribución automática/manifiesto publisher a CLIENTES todavía no implementados; no simular mediante archivos de configuración de esta rama. Sin rollout.

Antes de cualquier modificación operativa de `21`: comprobar commit base y consumidores, validar esquema/firma/hash y revisión, autorización expresa del operador, respaldo/rollback compatible y validación física NG y NE. Mantener exactamente configuración multimedia, systemd, rclone, PVR, STRM, bases de datos Kodi, firmware y demás rutas de distribución salvo cambios específicamente aprobados. No publicar RC19 como estable por pruebas unitarias. No subir exportaciones JSON privadas, tokens, claves, logs sensibles o payload de juegos. Preservar copias privadas y ensayar recuperación independiente de Git.

Estado final del handoff: `DOCUMENTATION_ONLY`, `NO_LIVE_BRANCH_CHANGE`, `NO_EDITORIAL_PUBLICATION`, `PRODUCTION_DOWNLOADS_DISABLED`, `CLIENT_ROLLOUT_NOT_AUTHORIZED`.
