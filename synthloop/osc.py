"""Tiny OSC encode helpers for talking to scsynth."""
from pythonosc.osc_bundle_builder import OscBundleBuilder, IMMEDIATELY
from pythonosc.osc_message import OscMessage
from pythonosc.osc_message_builder import OscMessageBuilder


def msg(addr, *args):
    b = OscMessageBuilder(addr)
    for a in args:
        if isinstance(a, bytes):
            b.add_arg(a, "b")
        elif isinstance(a, bool):
            b.add_arg(int(a), "i")
        else:
            b.add_arg(a)
    return b.build().dgram


def bundle(t, msgs):
    """t: epoch seconds, or None for immediate."""
    b = OscBundleBuilder(IMMEDIATELY if t is None else t)
    for m in msgs:
        b.add_content(OscMessage(m))
    return b.build().dgram


def s_new(defname, node, target, args, action=0):
    flat = []
    for k, v in args.items():
        flat += [k, float(v)]
    return msg("/s_new", defname, node, action, target, *flat)


def n_set(node, args):
    flat = []
    for k, v in args.items():
        flat += [k, float(v)]
    return msg("/n_set", node, *flat)
