# Finanzas de la Casa

App web para las finanzas del hogar. Combina la vista simple de Sure con lo que hacía falta de Firefly III:

- Cuentas, ahorros y tarjetas en RD$ y US$, con saldo al cierre de cada mes.
- Sobres dentro de una cuenta (por ejemplo, Ahorros Papi, Medicamentos Mami y Apartamento 302 dentro de Ingresos Adicionales).
- Gastos, ingresos y transferencias, también entre monedas.
- Presupuesto vs Real por grupo y subgrupo, mes a mes.
- Plantillas de nómina: registrar una quincena completa con un clic.
- Reglas de categorización automática.
- Importador de CSV o Excel del banco, que guarda las columnas de cada banco y detecta duplicados.
- Usuarios separados (Alejandro y Carmen) y respaldo diario automático.

Los datos se guardan en `/opt/finanzas-data/finanzas.db` (SQLite) y **no** están en este repositorio.

## Instalación en Proxmox

1. **Crea un contenedor Debian.** En la *Shell* del nodo de Proxmox:
   ```bash
   bash -c "$(curl -fsSL https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/ct/debian.sh)"
   ```
   Elige *Default Install* y anota la IP que muestra al final.
2. **Instala la app.** En la *Console* del nuevo contenedor (cambia `USUARIO` por tu usuario de GitHub):
   ```bash
   apt-get update && apt-get install -y git
   git clone https://github.com/USUARIO/finanzas-casa.git /opt/finanzas
   bash /opt/finanzas/install.sh
   ```
3. **Configúrala.** Abre `http://IP-DEL-CONTENEDOR` en el navegador:
   - crea los dos usuarios;
   - sube `datos_iniciales.json`, que trae las cuentas, las categorías, el presupuesto, las reglas y las plantillas de nómina;
   - entra en **Cuentas → Saldos iniciales** y escribe el saldo de cada cuenta al 31/12/2026.

Desde fuera de casa la abres con Tailscale, usando la misma IP.

**En el celular:** abre la dirección en Chrome (Android) o Safari (iPhone) y elige *Agregar a pantalla de inicio*.

## Actualizar

En la consola del contenedor:
```bash
bash /opt/finanzas/install.sh
```
Antes de actualizar, el script guarda una copia de la base de datos en `/opt/finanzas-data/respaldos/`.

## Comandos útiles

```bash
systemctl status finanzas      # ver si la app está corriendo
journalctl -u finanzas -n 50   # ver los últimos mensajes de error
ls /opt/finanzas-data/respaldos  # ver los respaldos guardados
```
