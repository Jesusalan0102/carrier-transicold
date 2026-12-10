# Paquete opcional de contenido de Carrier

Esta carpeta está **vacía a propósito** en el repositorio (el contenido se ignora en `.gitignore`).

Aquí va, si y solo si tienes derecho a usarlo, el material de Carrier que activa los módulos *PDI pre-entrega* y
*Alarm troubleshooting*:

```
pdi_templates.py
alarmas.json
alarmas_figuras/            (PNG)
assets/carrier_logo.png
assets/templates/pdi_x4_oficial.pdf
```

Sin estos archivos la aplicación funciona igual: esos dos módulos no aparecen en el menú y sus rutas responden 404.

Puedes guardar el paquete en otra carpeta y apuntar a ella con la variable `PAQUETE_CARRIER_DIR`
(en Docker, móntala como volumen de solo lectura).

**No** lo subas a un repositorio público ni lo incluyas en lo que entregas a otros clientes.
