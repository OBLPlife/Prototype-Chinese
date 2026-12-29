"""Report completed install work without rereading resources or polling the filesystem."""
import hashlib


class InstallProgress:
    def __init__(self, notify=None):
        self.notify = notify
        self.percent = 0

    def status(self, percent, message):
        self.percent = percent
        if self.notify is not None:
            self.notify(percent, message)

    def phase(self, start, end, label, total, unit, steps=100):
        """Report completed units even when a phase occupies little of the overall bar."""
        completed = 0
        last_step = None

        def advance(amount):
            nonlocal completed, last_step
            completed += amount
            percent = start + (end-start) * min(completed, total) // total if total else start
            step = (percent, steps * completed // total if total else 0)
            if step == last_step:
                return
            last_step = step
            message = label
            if total and unit == 'bytes':
                if total >= 1 << 20:
                    counts = f'{completed / (1 << 20):,.1f} / {total / (1 << 20):,.1f} MiB'
                elif total >= 1 << 10:
                    counts = f'{completed / (1 << 10):,.1f} / {total / (1 << 10):,.1f} KiB'
                else:
                    counts = f'{completed:,} / {total:,} B'
                message += '  ' + counts
            elif total:
                message += f'  {completed:,} / {total:,} {unit}'
            self.status(percent, message)

        advance(0)
        return advance

    def items(self, values, start, end, label, unit):
        advance = self.phase(start, end, label, len(values), unit)
        for item in values:
            yield item
            advance(1)


def as_progress(callback):
    if isinstance(callback, InstallProgress):
        return callback
    # Older Python callers supply a one-argument status callback.
    return InstallProgress((lambda percent, message: callback(message)) if callback else None)


def stream_digest(stream, advance=None, destination=None):
    if advance is None and destination is None:
        return hashlib.file_digest(stream, 'sha256').hexdigest()
    digest = hashlib.sha256()
    while block := stream.read(4 << 20):
        if destination is not None:
            destination.write(block)
        digest.update(block)
        if advance is not None:
            advance(len(block))
    return digest.hexdigest()
