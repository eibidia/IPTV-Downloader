<div align="center">

<img src="iptv_downloader/web/icon.svg" width="76" height="76" alt="">

# IPTV Downloader

**[English](README.md)** | **Español**

Descarga las películas y series de tu suscripción de IPTV<br>y haz copias a la medida de tu móvil o tu tableta.

[![Pruebas](https://github.com/eibidia/IPTV-Downloader/actions/workflows/tests.yml/badge.svg)](https://github.com/eibidia/IPTV-Downloader/actions/workflows/tests.yml)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-5f5f5f)](LICENSE)
[![Python 3.9 o posterior](https://img.shields.io/badge/python-3.9%2B-5f5f5f)](#instalación)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/es/hero-dark.webp">
  <img src="docs/images/es/hero-light.webp" width="880" alt="Un portátil con la vista Descargas, que dice cuántos minutos le quedan a cada película, junto a un móvil con una película y el botón de reproducir encima">
</picture>

</div>

Escribes el servidor, el usuario y la contraseña que te dio tu proveedor, o pegas un enlace M3U. La app te enseña las películas y series de esa cuenta y guarda en MP4 las que elijas, en la carpeta que tú digas. Cuando un título ya está ahí, te ofrece una copia más pequeña hecha para la pantalla en la que lo vas a ver.

Funciona en tu ordenador y se abre en el navegador. Vale para cualquier proveedor que use Xtream Codes o que te dé una lista M3U.

## Qué hace

- Enseña cuánto queda de cada título y de toda la cola, tanto al descargar como al optimizar.
- Sigue por donde iba si se corta la conexión o cierras la app a medias.
- Descarga una película, un capítulo o una temporada entera. También puedes seguir una serie, y sus capítulos nuevos se descargan solos mientras la app esté abierta.
- Trae 187 pantallas para elegir, casi todas de móviles y tabletas. Si falta la tuya, escribes su resolución y la app se la guarda.
- Te dice cuánto ocupará la copia pequeña antes de hacerla.
- Pone a los ficheros el nombre que esperan Plex, Jellyfin y Kodi, como en `Series/Serie/Temporada 01/Serie - S01E02 - Título.mp4`.
- Habla español e inglés, y el idioma se cambia arriba, en cualquier pantalla. Se ve clara u oscura según tengas el sistema.

## Cómo funciona

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/es/how-it-works-dark.svg">
    <img src="docs/images/es/how-it-works-light.svg" width="880" alt="De tu proveedor a tu ordenador, de ahí a tu carpeta y, si quieres, a tu móvil o tu tableta">
  </picture>
</p>

Casi todas las cuentas admiten una sola conexión a la vez, así que la app descarga un título y los demás esperan. Si estás usando la cuenta para ver la tele, ella también espera y lo intenta un poco más tarde.

Lo que llega pasa a MP4 sin tocar la imagen. Solo se convierten los formatos antiguos que un móvil no sabe reproducir.

La copia pequeña la haces si quieres. Antes de mandar el original a la papelera, la app comprueba que la copia se reproduce y que no le falta nada, y si lo prefieres te quedas con las dos.

## Instalación

| Necesitas | macOS | Windows | Linux |
|---|---|---|---|
| Python 3.9 o posterior | `brew install python` | `winget install Python.Python.3.14` | Casi siempre viene ya puesto |
| ffmpeg | `brew install ffmpeg` | `winget install Gyan.FFmpeg` | `sudo apt install ffmpeg` |

La app en sí no hay que instalarla. Descarga el código y arráncala:

```bash
git clone https://github.com/eibidia/IPTV-Downloader.git
cd IPTV-Downloader
python3 -m iptv_downloader
```

En Windows, la última línea es `py -m iptv_downloader`. Si no usas git, pulsa **Code** y luego **Download ZIP** al principio de esta página, descomprímelo y ejecuta esa misma línea dentro de la carpeta.

Para echarle un vistazo antes de escribir ninguna contraseña, arranca la demostración. Trae un proveedor inventado, y todo lo que descarga se borra al cerrarla:

```bash
python3 -m iptv_downloader --demo
```

### Un icono en el Mac

Esto construye `IPTV Downloader.app` y la deja en Aplicaciones, lista para abrirla con doble clic. Necesita las herramientas de línea de comandos de Apple (`xcode-select --install`).

```bash
macos/build_app.sh /Applications
```

La app hecha así también puede mandar vídeos por AirDrop a un iPhone o un iPad.

### Como comando

Con [pipx](https://pipx.pypa.io) la arrancas desde cualquier carpeta escribiendo `iptv-downloader`:

```bash
pipx install git+https://github.com/eibidia/IPTV-Downloader
```

## La primera vez

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/es/first-run-dark.webp">
    <img src="docs/images/es/first-run-light.webp" width="880" alt="Los tres pasos de la primera vez: tu proveedor, la carpeta donde guardar y tu pantalla">
  </picture>
</p>

1. Tu proveedor: el servidor con su puerto, el usuario y la contraseña. Si solo tienes un enlace M3U con el usuario y la contraseña dentro, pégalo y la app los encuentra.
2. La carpeta para tus películas y series. Puede estar en un disco externo.
3. El móvil, la tableta o la tele donde las ves. Puedes saltarte este paso y añadir luego los que quieras en Ajustes.

## En español o en inglés

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/es/languages-dark.webp">
    <img src="docs/images/es/languages-light.webp" width="880" alt="El catálogo en español y en inglés. Los dos idiomas están debajo del nombre de la app, con el que se está usando en negrita">
  </picture>
</p>

La app arranca en el idioma de tu navegador, o en inglés si no es ninguno de los dos. Para cambiarlo, pulsa **Español** o **English** arriba, en cualquier pantalla. Te quedas donde estabas y la próxima vez se acuerda. Lo que dice en el terminal también cambia.

El idioma del sonido se elige aparte, en Ajustes. Mientras no elijas uno, en el MP4 va primero el de la app.

## Descargar

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/es/catalog-dark.webp">
    <img src="docs/images/es/catalog-light.webp" width="880" alt="El catálogo, con las categorías a la izquierda. Unas portadas están en color y otras en gris">
  </picture>
</p>

Las categorías son las de tu proveedor. Las portadas están en gris hasta que tienes el título, y entonces cogen su color.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/es/downloads-dark.webp">
    <img src="docs/images/es/downloads-light.webp" width="880" alt="La vista Descargas: a una película le quedan 6 minutos y lleva el 63 %, y otra se está optimizando para un iPhone 17 Pro">
  </picture>
</p>

Descargas te dice los minutos que quedan, el porcentaje y a qué hora estará todo listo. Puedes pausar un título o todos, por ejemplo para ver la tele, y luego siguen desde el mismo punto.

## Optimizar para tu dispositivo

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/es/optimize-dark.webp">
    <img src="docs/images/es/optimize-light.webp" width="880" alt="La ventana Optimizar, con el tamaño de cada calidad, los idiomas que se quedan y qué hacer con el fichero original">
  </picture>
</p>

Una película en 4K tiene más píxeles de los que enseña casi cualquier móvil, y muchas en 1080p ocupan más de lo que necesitan. La app reduce la imagen hasta tu pantalla, si es más grande, y la vuelve a codificar. El tamaño de cada calidad sale de medir trozos cortos de esa misma película, así que sabes lo que te va a quedar antes de empezar.

| Calidad | Imagen | Sonido |
|---|---|---|
| Máxima | Hasta la resolución completa de la pantalla. Sirve también para la tele | Se queda como venía si el dispositivo lo reproduce |
| Equilibrada | Hasta la resolución completa de la pantalla, en un fichero más pequeño | Conserva el 5.1 |
| Ligera | Un 70 % de esa resolución, más o menos. Se pierde algo de detalle | Pasa a estéreo |

Un vídeo nunca se amplía. El HDR se conserva si tu pantalla lo tiene y eliges H.265; si no, los colores se convierten para que no se vean apagados. Cuando apenas hay nada que ahorrar, la app no te lo ofrece.

En un Mac con Apple silicon trabaja el chip. En los demás ordenadores le toca al procesador, y una película tarda bastante más.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/es/devices-dark.webp">
    <img src="docs/images/es/devices-light.webp" width="880" alt="Ajustes, con cuatro dispositivos guardados: un iPhone, un Galaxy, un iPad y la pantalla de un coche añadida a mano">
  </picture>
</p>

Tus dispositivos se guardan en Ajustes, donde marcas el habitual. En la lista están iPhone, iPad, Samsung Galaxy, Google Pixel, Xiaomi, Redmi, POCO, Motorola, OnePlus, OPPO, HONOR y Nothing, además de tabletas de otras marcas y los tamaños de tele corrientes. Para cualquier otro está **Escribir la resolución**: un nombre, el ancho y el alto, si la pantalla muestra HDR y el formato de vídeo. H.265 deja ficheros más pequeños. H.264 se reproduce casi en cualquier sitio, también en aparatos viejos.

## Qué proveedores valen

| Lo que tienes | ¿Funciona? |
|---|---|
| Servidor, usuario y contraseña (Xtream Codes) | Sí |
| Un enlace M3U con el usuario y la contraseña dentro | Sí. La app inicia sesión con ellos, como en el caso anterior |
| Cualquier otro enlace `.m3u` o `.m3u8` | Sí, con las películas y series que haya en la lista |
| Canales en directo | No, la app es para películas y series |
| Un portal Stalker o MAG | Todavía no |
| Un fichero M3U guardado en tu ordenador | Todavía no |

Si el tuyo debería funcionar y no lo hace, [abre una incidencia](https://github.com/eibidia/IPTV-Downloader/issues/new/choose). No pongas en ella el servidor, el usuario ni la contraseña.

## Tu contraseña y tus ficheros

| Qué | Dónde está |
|---|---|
| La contraseña o el enlace M3U | En el Llavero en macOS, en el Administrador de credenciales en Windows y en el depósito de claves del sistema en Linux. Si no hay ninguno, la app te la pide cada vez |
| Los ajustes, la cola y las descargas a medias | `~/Library/Application Support/IPTV Downloader` en macOS, `%LOCALAPPDATA%\IPTV Downloader` en Windows, `~/.local/share/iptv-downloader` en Linux |
| Los vídeos | En la carpeta que elegiste |

La app se conecta a tu proveedor y a las direcciones a las que él la manda, y a ningún sitio más. No recoge estadísticas. Las portadas las carga tu navegador desde donde diga el catálogo de tu proveedor, así que quien las aloja ve tu dirección IP.

Muchos proveedores solo tienen direcciones `http://`. Con ellas, el usuario y la contraseña viajan sin cifrar, uses la app que uses. Si el tuyo tiene una `https://`, escribe esa.

Algunos proveedores rechazan los programas que no conocen, y por eso la app se presenta como un navegador. Puedes cambiarlo al iniciar sesión, en **Más opciones**.

En Linux, para guardar la contraseña hace falta `secret-tool` (`sudo apt install libsecret-tools`). [SECURITY.md](SECURITY.md), en inglés, entra en más detalle y explica cómo avisar de un problema.

## Qué se ha probado

Se ha escrito en un Mac con Apple silicon, que es también donde se ha probado a mano. Con cada cambio, GitHub pasa las pruebas en macOS, Windows y Linux. Inician sesión en un proveedor inventado que tiene las manías de siempre, descargan de él, cortan la conexión a medias, y convierten y optimizan vídeos de verdad.

Los proveedores reales son muy distintos entre sí, y en Windows y Linux nadie la ha usado todavía a diario. Si lo haces, ayuda mucho que cuentes en una [incidencia](https://github.com/eibidia/IPTV-Downloader/issues/new/choose) cómo te ha ido, aunque todo funcione.

## Colaborar

Cualquiera puede mejorarla. Añadir un móvil es una línea en [`devices.json`](iptv_downloader/devices.json), y un idioma nuevo es un fichero por traducir. [CONTRIBUTING.md](CONTRIBUTING.md), en inglés, explica cómo está organizado el código, cómo pasar las pruebas y qué trabajos están esperando a alguien. Las incidencias puedes escribirlas en español.

## Licencia

[MIT](LICENSE). Úsala, cámbiala y compártela como quieras.

La app no trae canales, listas ni cuentas, y tampoco te dirá dónde encontrarlos. Úsala con servicios que tengas derecho a usar, y solo para descargar lo que permitan ellos y la ley del sitio donde vives.

Las películas de las imágenes son de dominio público o tienen una licencia libre, y salen de la demostración. Los tamaños y los tiempos son ejemplos.
