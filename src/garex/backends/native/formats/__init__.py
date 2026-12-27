"""Pure-Python native visual novel format decoders and creators.

Each module in this package implements a ``NativeFormat`` subclass and registers
itself with ``@register_format`` upon import. Formats declare any alternative
names via their ``aliases`` class attribute.
"""
