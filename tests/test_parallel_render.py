"""Multi-core rendering must reproduce single-threaded height maps exactly."""
import unittest
from unittest.mock import patch

import numpy as np

import dial_patterns as app

# Small enough to keep the suite quick; with 16-row strips and 4 threads this
# splits each map into 8 uneven strips (37 or 38 rows), exercising the joins.
PIXELS = 300
ZONES = [dict(shape='circle', x_mm=-3, y_mm=4, width_mm=5, feather_mm=.6, level=.4),
         dict(shape='rectangle', x_mm=5, y_mm=-6, width_mm=6, height_mm=2,
              clearance_mm=.3, level=1)]


def cases():
    for pattern in app.PATTERNS:
        yield pattern, {}
        yield pattern, dict(rotation=33, phase=.27, invert=True, circular=True,
                            background=.3, exclusion_zones=ZONES)
    for pattern in sorted(app.DOME_PATTERNS):
        yield pattern, dict(dome=.8, rotation=12)
    for style in app.ENUM_FIELDS['asanoha_style']:
        yield 'asanoha', dict(asanoha_style=style)
    for style in app.ENUM_FIELDS['fishscales_style']:
        yield 'fishscales', dict(fishscales_style=style, softness=.4)
    for layout in app.ENUM_FIELDS['brick_layout']:
        for style in app.ENUM_FIELDS['brick_style']:
            yield 'brick', dict(brick_layout=layout, brick_style=style)
    yield 'spirograph', dict(spirograph_style='rounded')


class ParallelRenderTests(unittest.TestCase):
    def render(self, threads, pattern, options):
        with patch.object(app, '_RENDER_THREADS', threads), \
             patch.object(app, '_MIN_STRIP_ROWS', 16):
            array, meta = app.render(pattern=pattern, pixels=PIXELS, **options)
        return array, meta

    def test_strips_match_whole_image_byte_for_byte(self):
        for pattern, options in cases():
            with self.subTest(pattern=pattern, **{k: v for k, v in options.items()
                                                    if k != 'exclusion_zones'}):
                whole, whole_meta = self.render(1, pattern, options)
                with patch.object(app, '_render_executor', wraps=app._render_executor) as pool:
                    split, split_meta = self.render(4, pattern, options)
                # Spirograph renders in one piece by design; all others must split.
                self.assertEqual(pool.called, pattern != 'spirograph')
                self.assertEqual(split.dtype, np.uint16)
                self.assertEqual(split.shape, (PIXELS, PIXELS))
                np.testing.assert_array_equal(split, whole)
                self.assertEqual(split_meta, whole_meta)

    def test_asanoha_peak_is_image_wide(self):
        # Each strip alone would normalize to its own peak; the joined map must not.
        for style in ('faceted', 'rounded'):
            with self.subTest(style=style):
                whole, _ = self.render(1, 'asanoha', dict(asanoha_style=style, pitch_mm=3))
                split, _ = self.render(4, 'asanoha', dict(asanoha_style=style, pitch_mm=3))
                self.assertEqual(int(split.max()), 65535)
                np.testing.assert_array_equal(split, whole)

    def test_errors_from_strips_reach_the_caller(self):
        def failing_rows(y_coord):
            if y_coord[0] > 0:
                raise RuntimeError('strip failed')
            return np.zeros((len(y_coord), PIXELS), np.float32)
        coord = np.linspace(-1, 1, PIXELS, dtype=np.float32)
        with patch.object(app, '_RENDER_THREADS', 4), patch.object(app, '_MIN_STRIP_ROWS', 16):
            with self.assertRaisesRegex(RuntimeError, 'strip failed'):
                app._render_rows(failing_rows, coord)

    def test_thread_count_setting(self):
        with patch.dict('os.environ', {'DIAL_RENDER_THREADS': '3'}):
            self.assertEqual(app._default_render_threads(), 3)
        with patch.dict('os.environ', {'DIAL_RENDER_THREADS': 'lots'}), \
             patch('os.cpu_count', return_value=12):
            self.assertEqual(app._default_render_threads(), 8)
        with patch.dict('os.environ', {'DIAL_RENDER_THREADS': ''}), \
             patch('os.cpu_count', return_value=1):
            self.assertEqual(app._default_render_threads(), 1)


if __name__ == '__main__':
    unittest.main()
