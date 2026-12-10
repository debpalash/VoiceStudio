#!/usr/bin/env python3
"""Generate Android vectors/adaptive icons from the canonical SVG and theme tokens."""
import argparse
import json
import re
import runpy
from pathlib import Path
import xml.etree.ElementTree as ET

ANDROID = 'http://schemas.android.com/apk/res/android'
AAPT = 'http://schemas.android.com/aapt'
SVG = 'http://www.w3.org/2000/svg'
ET.register_namespace('android', ANDROID)
ET.register_namespace('aapt', AAPT)

def android(**attrs):
    return {f'{{{ANDROID}}}{key}': str(value) for key, value in attrs.items()}

def generate(repository, output):
    contributors = runpy.run_path(str(repository / "scripts/prepare_mobile_contributors.py"))
    contributors["prepare_android_icons"](repository, output)
    logo = ET.parse(repository / 'docs/logo.svg').getroot()
    tokens = json.loads((repository / 'mobile/contract/tokens.json').read_text())
    canvas = next(p for p in tokens['palettes'] if p['id'] == 'default')['colors'][tokens['defaultMode']]['canvas']
    # Contract colors are RGBA; Android resources use ARGB.
    canvas = '#' + canvas[7:9] + canvas[1:7]
    gradients = {node.attrib['id']: node for node in logo.iter() if node.tag in (f'{{{SVG}}}linearGradient', f'{{{SVG}}}radialGradient')}

    def write(name, node):
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        ET.indent(node)
        ET.ElementTree(node).write(target, encoding='utf-8', xml_declaration=True)

    def paint(node, target, value, opacity=None, monochrome=False):
        if value == 'none':
            # Android vectors need a color, and themed icons must keep
            # deliberately unpainted SVG paths transparent too.
            node.attrib.update(android(**{target: '#00000000'}))
        elif monochrome:
            node.attrib.update(android(**{target: '#FFFFFFFF'}))
        elif value.startswith('url(#'):
            node.append(gradient(gradients[value[5:-1]], target))
        else:
            alpha = '' if opacity is None else f'{round(float(opacity) * 255):02X}'
            node.attrib.update(android(**{target: '#' + alpha + value.lstrip('#')}))

    def gradient(source, target):
        attr = ET.Element(f'{{{AAPT}}}attr', {'name': f'android:{target}'})
        if source.tag == f'{{{SVG}}}radialGradient':
            # Android radial gradients are circles: accept only a uniform scale.
            transform = source.attrib.get('gradientTransform')
            if transform is None:
                center = (source.attrib.get('cx', '0'), source.attrib.get('cy', '0'))
                radius = source.attrib.get('r', '0')
            else:
                move = re.search(r'translate\(([-\d.]+)[ ,]+([-\d.]+)\)', transform)
                scale = re.search(r'scale\(([-\d.]+)\)', transform)
                if not (move and scale):
                    raise ValueError(f"radial gradient {source.attrib.get('id')!r} needs translate(x y) and a uniform scale(r)")
                center, radius = (move[1], move[2]), scale[1]
            geometry = android(type='radial', centerX=center[0], centerY=center[1], gradientRadius=radius)
        else:
            geometry = android(type='linear', startX=source.attrib['x1'], startY=source.attrib['y1'],
                               endX=source.attrib['x2'], endY=source.attrib['y2'])
        converted = ET.SubElement(attr, 'gradient', geometry)
        for stop in source:
            alpha = round(float(stop.attrib.get('stop-opacity', '1')) * 255)
            ET.SubElement(converted, 'item', android(offset=stop.attrib.get('offset', '0'),
                                                     color=f'#{alpha:02X}' + stop.attrib['stop-color'].lstrip('#')))
        return attr

    def rect(node):
        x, y, w, h = (float(node.attrib.get(k, 0)) for k in ('x', 'y', 'width', 'height'))
        r = float(node.attrib.get('rx', 0))
        return (f'M{x + r:g} {y:g}h{w - 2 * r:g}a{r:g} {r:g} 0 0 1 {r:g} {r:g}v{h - 2 * r:g}'
                f'a{r:g} {r:g} 0 0 1 {-r:g} {r:g}h{2 * r - w:g}a{r:g} {r:g} 0 0 1 {-r:g} {-r:g}'
                f'v{2 * r - h:g}a{r:g} {r:g} 0 0 1 {r:g} {-r:g}z')

    def shape(parent, element, monochrome=False, data=None):
        attrs = android(pathData=data or (element.attrib['d'] if element.tag == f'{{{SVG}}}path' else rect(element)))
        for source, target in [('stroke-width', 'strokeWidth'), ('stroke-linecap', 'strokeLineCap'), ('stroke-linejoin', 'strokeLineJoin')]:
            if source in element.attrib:
                attrs.update(android(**{target: element.attrib[source]}))
        if 'stroke' in element.attrib and 'stroke-width' not in element.attrib:
            attrs.update(android(strokeWidth='1'))  # SVG's default; Android's is 0.
        node = ET.SubElement(parent, 'path', attrs)
        for source, target in [('stroke', 'strokeColor'), ('fill', 'fillColor')]:
            if element.attrib.get(source):
                paint(node, target, element.attrib[source], element.attrib.get(f'{source}-opacity'), monochrome)

    def canvas_group(root):
        # The mark fills the adaptive icon safe zone: 0.9 of its 64 units, 25.2 in from each edge of 108.
        return ET.SubElement(root, 'group', android(scaleX='.9', scaleY='.9', translateX='25.2', translateY='25.2'))

    def vector(adaptive=False, monochrome=False, tile=False):
        size = 108 if adaptive else 64
        root = ET.Element('vector', android(width=f'{size}dp', height=f'{size}dp', viewportWidth=size, viewportHeight=size))
        parent = canvas_group(root) if adaptive else root
        # The standalone logo keeps its rounded tile; launcher layers carry only the mark.
        for element in logo:
            if element.tag == f'{{{SVG}}}path' or (tile and element.tag == f'{{{SVG}}}rect'):
                shape(parent, element, monochrome)
        return root

    def launcher_background():
        # The same full-bleed tile as the iOS icon: the logo's tile gradients, no rounded edge,
        # because the launcher applies its own mask.
        root = ET.Element('vector', android(width='108dp', height='108dp', viewportWidth=108, viewportHeight=108))
        group = canvas_group(root)
        for element in logo.findall(f'{{{SVG}}}rect'):
            ET.SubElement(group, 'path', android(pathData='M-28 -28H92V92H-28Z')).append(
                gradient(gradients[element.attrib['fill'][5:-1]], 'fillColor'))
        return root

    write('drawable/vs_logo.xml', vector(tile=True))
    write('drawable/vs_launcher_background.xml', launcher_background())
    write('drawable/vs_launcher_foreground.xml', vector(adaptive=True))
    write('drawable/vs_launcher_monochrome.xml', vector(adaptive=True, monochrome=True))
    colors = ET.Element('resources')
    ET.SubElement(colors, 'color', {'name': 'vs_canvas'}).text = canvas
    write('values/brand_colors.xml', colors)
    # Adaptive icons are available on every supported Android version. Older
    # Android versions ignore the monochrome child; API 33+ uses it for theming.
    icon = ET.Element('adaptive-icon')
    ET.SubElement(icon, 'background', android(drawable='@drawable/vs_launcher_background'))
    ET.SubElement(icon, 'foreground', android(drawable='@drawable/vs_launcher_foreground'))
    ET.SubElement(icon, 'monochrome', android(drawable='@drawable/vs_launcher_monochrome'))
    write('mipmap-anydpi/ic_launcher.xml', icon)
    for legacy in ['mipmap-anydpi-v26', 'mipmap-anydpi-v33']:
        stale = output / legacy / 'ic_launcher.xml'
        if stale.exists():
            stale.unlink()
            if not any(stale.parent.iterdir()):
                stale.parent.rmdir()
    splash = ET.Element('layer-list')
    ET.SubElement(splash, 'item', android(drawable='@color/vs_canvas'))
    ET.SubElement(splash, 'item', android(drawable='@drawable/vs_logo', gravity='center', width='96dp', height='96dp'))
    write('drawable/vs_splash.xml', splash)

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    generate(Path(__file__).resolve().parents[3], args.output)
