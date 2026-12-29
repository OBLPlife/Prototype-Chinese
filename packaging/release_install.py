"""Install the packaged, complete localization and selectively restore prior files."""
import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from zipfile import ZipFile

if (Path(__file__).resolve().parent.parent / 'tools' / 'setup.py').is_file():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import setup
from install_progress import InstallProgress, as_progress, stream_digest

ARCHIVE = setup.OWN
RUNTIME = setup.RUNTIME
STATE = 'PrototypeZh/state.json'
CEMENT = 'cementfiles.p3d'
FILES = (ARCHIVE, RUNTIME, STATE, CEMENT)
BACKUP_FILE = {ARCHIVE: ARCHIVE, RUNTIME: RUNTIME, STATE: 'state.json', CEMENT: CEMENT}
WARNING = '所需资源存在变化，可能无法达到预期效果，是否继续安装？'
PREVIOUS = 'release_setup_backup'
PARTIAL = 3
UNCHANGED = 4  # IPC only. Do not animate a successful check as a new installation.
STAMP = re.compile(r'BeforeSetup-\d{8}T\d{12}Z')


def file_hash(path, advance=None):
    if not path.exists():
        return None
    with path.open('rb') as stream:
        return stream_digest(stream, advance)


def byte_total(paths):
    size = 0
    for path in paths:
        try:
            size += path.stat().st_size
        except FileNotFoundError:
            pass
    return size


def current_hashes(game, progress, end):
    advance = progress.phase(2, end, '正在检查已有文件', byte_total(game / name for name in FILES), 'bytes')
    return {name: file_hash(game / name, advance) for name in FILES}


def json_bytes(data):
    return json.dumps(data, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def copy_verified(stream, target, expected, advance=None):
    with target.open('xb') as out:
        digest = stream_digest(stream, advance, out)
        out.flush()
        os.fsync(out.fileno())
    if digest != expected:
        raise ValueError('汉化文件校验失败，请重新取得安装包或备份。')


@contextmanager
def open_package(path):
    if path.is_dir():
        yield (lambda name: (path / name).open('rb')), (lambda name: (path / name).stat().st_size)
    else:
        with ZipFile(path) as z:
            yield (lambda name: z.open('package/' + name)), (lambda name: z.getinfo('package/' + name).file_size)


def read_registration(game):
    if (game / CEMENT).is_file():
        return (game / CEMENT).read_bytes()
    if (game / 'art.rcf').is_file() and (game / 'scripts.rcf').is_file():
        return None
    raise ValueError('请把安装器放进《虐杀原形》的游戏目录，与 cementfiles.p3d 放在一起。')


def parse_registration(data):
    if data is None:
        return None
    try:
        return setup.cement_edit(data, True)
    except (ValueError, UnicodeError, IndexError, KeyError, OverflowError, setup.struct.error):
        return None


def read_state(game):
    try:
        obj = json.loads((game / STATE).read_bytes())
        return obj if isinstance(obj, dict) else {}
    except (FileNotFoundError, ValueError, UnicodeError):
        return {}


def backup_path(game, state):
    name = state.get(PREVIOUS)
    if isinstance(name, str) and STAMP.fullmatch(name):
        directory = game / 'PrototypeZh' / name
        if (directory / 'before.json').is_file():
            return directory
    return None


def keep_snapshot(game, stage, before, advance=None):
    directory = stage / 'before'
    directory.mkdir()
    for name in FILES:
        if before[name] is not None:
            with (game / name).open('rb') as src:
                copy_verified(src, directory / BACKUP_FILE[name], before[name], advance)
    (directory / 'before.json').write_bytes(json_bytes(before))
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    target = game / 'PrototypeZh' / ('BeforeSetup-' + stamp)
    directory.rename(target)
    return target


def undo_pending(game, progress=None):
    marker = game / 'PrototypeZh/setup.pending'
    if not marker.is_file():
        return
    directory = marker.read_text('ascii')
    if not re.fullmatch(r'\.PrototypeZh-setup-[a-z0-9_]+', directory):
        raise ValueError('安装恢复记录无法读取，请保留现场和备份。')
    stage = game / directory
    if not stage.is_dir() or stage.resolve() != stage:
        raise ValueError('恢复目录无效，请保留恢复记录及备份。')
    operations = json.loads((stage / 'plan.json').read_bytes())
    if not isinstance(operations, list) or not 0 < len(operations) <= len(FILES):
        raise ValueError('恢复清单无效，请保留恢复记录及备份。')
    outer = as_progress(progress)
    def notify(value, text):
        try:
            outer.status(value, text)
        except Exception:
            # A broken progress channel must not interrupt file recovery.
            pass
    progress = InstallProgress(notify)
    progress.percent = outer.percent
    # The requested operation has stopped. Keep its percentage and show the
    # reverse transaction's own file and byte counters, including on restart.
    attempted, seen = [], set()
    for index, (name, before, after) in enumerate(operations):
        if (name not in FILES or name in seen or before == after or
                any(v is not None and (not isinstance(v, str) or not re.fullmatch('[0-9a-f]{64}', v))
                    for v in (before, after))):
            raise ValueError('安装恢复记录无效，已保留恢复副本。')
        seen.add(name)
        if (stage / ('attempt-' + str(index))).is_file():
            if index != len(attempted):
                raise ValueError('安装恢复步骤不连续，已保留恢复副本。')
            attempted.append((index, name, before, after))
        elif (stage / ('old-' + str(index))).exists() or file_hash(game / name) != before:
            raise ValueError('缺少恢复步骤记录，已保留现场。' + name)
    for position, (index, name, before, after) in enumerate(reversed(attempted)):
        original, target = stage / ('old-' + str(index)), game / name
        label = f'正在回滚文件（{position}/{len(attempted)}）'
        def checked(path):
            return file_hash(path, progress.phase(progress.percent, progress.percent,
                                                   label, byte_total([path]), 'bytes'))
        try:
            current = checked(target)
            # attempt-N is written before the rename. The original may already
            # be in place after a failed rename or an earlier recovery attempt.
            if current != before:
                if current is not None and current != after:
                    raise ValueError('目标已被其他程序更改')
                if before is None:
                    target.unlink()
                else:
                    if checked(original) != before:
                        raise ValueError('原件缺失或校验失败')
                    original.replace(target)
                if checked(target) != before:
                    raise ValueError('恢复后校验失败')
        except (OSError, ValueError) as err:
            raise ValueError(f'回滚未完成，未恢复 {name}（{err}）。已保留恢复副本 {directory} '
                             '和 PrototypeZh/setup.pending，请核对原件后重试。') from err
        progress.status(progress.percent, f'正在回滚文件（{position+1}/{len(attempted)}）')
    progress.status(progress.percent, '正在清理回滚记录')
    marker.unlink()
    shutil.rmtree(stage)


def commit(game, stage, changes, before, progress=None, label='正在替换文件并注册汉化', start=96):
    # Sources are fully staged on the game volume. Record the original files by
    # rename; even an interrupted process can roll back on the next invocation.
    operations = [(name, before[name], after) for name, (_, after) in changes.items()
                  if before[name] != after]
    if not operations:
        return
    progress = as_progress(progress)
    sizes = [byte_total([game / name]) for name, _, _ in operations]
    total = sum(sizes)
    checked = 0
    (stage / 'plan.json').write_bytes(json_bytes(operations))
    marker = game / 'PrototypeZh/setup.pending'
    with marker.open('x', encoding='ascii') as stream:
        stream.write(stage.name)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        for index, (name, old, new) in enumerate(operations):
            target = game / name
            # On restore, rechecking the installed archive can be the largest
            # remaining task, even when the original installation had no backup.
            if start < 96 and total:
                low = start + (96 - start) * checked // total
                checked += sizes[index]
                high = start + (96 - start) * checked // total
            else:
                low = high = 96 + 3 * index // len(operations)
            phase = f'{label}（{index + 1}/{len(operations)}）'
            advance = progress.phase(low, high, phase, sizes[index], 'bytes')
            if file_hash(target, advance) != old:
                raise ValueError('安装过程中目标文件又被更改，请关闭其他正在写入游戏目录的程序后重试。' + name)
            (stage / ('attempt-' + str(index))).touch(exist_ok=False)
            if old is not None:
                target.rename(stage / ('old-' + str(index)))
            if new is not None:
                changes[name][0].rename(target)
        # Keep rollback data until the files on disk match the intended result.
        verify = progress.phase(98, 99, '正在回读并校验文件',
                                byte_total(game / name for name in changes), 'bytes')
        for name, (_, expected) in changes.items():
            if file_hash(game / name, verify) != expected:
                raise ValueError('写入后校验失败。' + name)
        progress.status(99, label)
        marker.unlink()
    except BaseException as error:
        undo_pending(game, progress)
        if not isinstance(error, Exception):
            raise
        raise ValueError(f'{label}失败，已回滚并核对原件。{error}') from error


@contextmanager
def staging(game):
    stage = Path(tempfile.mkdtemp(prefix='.PrototypeZh-setup-', dir=game))
    try:
        yield stage
    finally:
        # Keep all displaced bytes if automatic recovery itself was interrupted.
        marker = game / 'PrototypeZh/setup.pending'
        if not marker.exists() or marker.read_text('ascii') != stage.name:
            if stage.exists():
                shutil.rmtree(stage)


def small_file(stage, name, data):
    target = stage / name
    target.write_bytes(data)
    return target, hashlib.sha256(data).hexdigest()


def install(game, package, confirm, progress):
    progress = as_progress(progress)
    progress.status(2, '正在读取安装记录')
    undo_pending(game, progress)
    original = read_registration(game)
    registration = parse_registration(original)
    if registration is None:
        template = Path(__file__).with_name('registration.p3d').read_bytes()
        registered, groups = setup.cement_edit(template, True)
    else:
        registered, groups = registration
    with open_package(package) as (source, source_size), ExitStack() as stack:
        with source('manifest.json') as stream:
            manifest = json.load(stream)
        support = setup.runtime_spec(manifest)
        if not support:
            raise ValueError('安装包缺少汉化运行库清单。')
        state = read_state(game)
        before = current_hashes(game, progress, 6)
        archive_hash = manifest['archive_sha256']
        runtime_hash = support['sha256']
        prior_runtime = state.get('runtime_support') or {}
        current_own = state.get('archive_sha256')
        current_dll = prior_runtime.get('sha256') if isinstance(prior_runtime, dict) else None
        external = ((before[ARCHIVE] is not None and before[ARCHIVE] != current_own)
                    or (before[RUNTIME] is not None and before[RUNTIME] != current_dll)
                    or (before[STATE] is not None and not state))
        engine = setup.engine_runtime_status(game, bool(support.get('font_buffers')),
                                             bool(support.get('font_lookup')),
                                             bool(support.get('font_kerning')),
                                             bool(support.get('subtitles')))
        inputs = None
        if 'distribution' in manifest:
            import delta_resources
            if manifest['distribution'].get('format') != delta_resources.FORMAT:
                raise ValueError('无法识别该汉化分发格式。')
            inputs = stack.enter_context(delta_resources.LocalSources(game, manifest['resources'], groups, progress))
            changed = inputs.changed
        else:
            advance = progress.phase(6, 25, '正在核对本地资源', len(manifest['resources']), '项')
            changed = next(setup.resource_differences(game, manifest, groups, advance), None) is not None
        if changed or external or registration is None or not engine['compatible']:
            if not confirm():
                return '已取消安装。', 2
        same_archive = before[ARCHIVE] == archive_hash
        if inputs is not None and not inputs.baseline:
            same_archive = (before[ARCHIVE] is not None and before[ARCHIVE] == current_own
                            and state.get('delta_input_sha256') == inputs.fingerprint
                            and state.get('reference_archive_sha256') == archive_hash)
        if (not external and same_archive and before[RUNTIME] == runtime_hash
                and state.get('version') == manifest['version'] and registered == original):
            return install_result(state.get('delta_result'), len(manifest['resources']),
                                  inputs is not None, repeated=True)

        with staging(game) as stage:
            changes = {}
            report = None
            files = [(RUNTIME, runtime_hash)]
            if inputs is None:
                files.insert(0, (ARCHIVE, archive_hash))
            else:
                generated, report = delta_resources.generate(stage / ARCHIVE, inputs, source, manifest, progress)
                changes[ARCHIVE] = (stage / ARCHIVE, generated)
            needed = [(name, expected) for name, expected in files if before[name] != expected]
            if needed:
                start, label = (90, '正在写入汉化运行库') if inputs is not None else (25, '正在解压并校验汉化文件')
                advance = progress.phase(start, 92, label, sum(source_size(name) for name, _ in needed), 'bytes')
                for name, expected in needed:
                    with source(name) as stream:
                        copy_verified(stream, stage / name, expected, advance)
                    changes[name] = (stage / name, expected)
            (game / 'PrototypeZh').mkdir(exist_ok=True)
            baseline = backup_path(game, state)
            if baseline is None or external:
                size = byte_total(game / name for name in FILES if before[name] is not None)
                advance = progress.phase(92, 96, '正在备份原有文件', size, 'bytes')
                baseline = keep_snapshot(game, stage, before, advance)
            progress.status(96, '正在准备更新资源注册')
            stamp = datetime.now(timezone.utc).isoformat()
            installed = dict(manifest, installed_utc=stamp, cement_backup=baseline.name + '/' + CEMENT,
                             cement_before_sha256=before[CEMENT], cement_after_sha256=setup.sha(registered))
            installed[PREVIOUS] = baseline.name
            if inputs is not None:
                installed.update(reference_archive_sha256=archive_hash, archive_sha256=generated,
                                 delta_input_sha256=inputs.fingerprint, delta_result=report)
                inputs.check_files()
            changes[STATE] = small_file(stage, 'new-state.json', json_bytes(installed))
            changes[CEMENT] = small_file(stage, 'new-cement.p3d', registered)
            if read_registration(game) != original:
                raise ValueError('安装期间资源注册表被其他程序更改，请重试。')
            commit(game, stage, changes, before, progress)
    return install_result(report, len(manifest['resources']), inputs is not None)


def install_result(report, required, delta, repeated=False):
    if delta:
        if not isinstance(report, dict) or not all(isinstance(report.get(k), list) for k in ('omitted', 'partial')):
            return '安装记录缺少汉化匹配明细，无法确认完整性。请保留备份并检查安装记录。', PARTIAL
        affected = len(report['omitted']) + len(report['partial'])
        if affected or report.get('generated') != required:
            prefix = '当前汉化不完整，本次未改动。' if repeated else '仅写入了匹配的内容。'
            detail = f'有 {affected} 项本地资源未能完整汉化。' if affected else '资源数量不符。'
            return prefix + detail + '请检查 PrototypeZh/state.json。', PARTIAL
    if repeated:
        return '当前版本已安装，核对无误，本次未改动。', UNCHANGED
    return '简体中文补丁已安装。', 0


def restore(game, progress):
    progress = as_progress(progress)
    progress.status(2, '正在读取还原记录')
    if not game.is_dir():
        raise ValueError('找不到游戏目录。')
    undo_pending(game, progress)
    original = read_registration(game)
    state = read_state(game)
    if not state:
        if (game / STATE).exists():
            raise ValueError('当前汉化安装记录无法读取，请保留备份。')
        return '当前没有可还原的汉化安装。', UNCHANGED
    baseline = backup_path(game, state)
    if PREVIOUS in state and baseline is None:
        raise ValueError('缺少本次安装的还原备份，请恢复 PrototypeZh 备份目录后重试。')
    if not baseline and not state.get('archive_sha256'):
        raise ValueError('当前记录无法识别为汉化安装。')
    before = current_hashes(game, progress, 52)
    if not baseline:
        # A restored legacy installation keeps its own original state.json.
        for path in (game / 'PrototypeZh').glob('BeforeSetup-*/restored-state.txt'):
            if path.read_text('ascii') == before[STATE]:
                return '本次安装已还原，无需重复操作。', UNCHANGED
    prior = {name: None for name in FILES}
    previous = None
    previous_groups = None
    if baseline:
        prior = json.loads((baseline / 'before.json').read_bytes())
        if set(prior) != set(FILES) or file_hash(baseline / CEMENT) != prior[CEMENT]:
            raise ValueError('安装前的注册表备份校验失败。')
        if prior[CEMENT] is not None:
            previous = (baseline / CEMENT).read_bytes()
            parsed = parse_registration(previous)
            previous_groups = parsed[1] if parsed else None
    retained = False
    if baseline and original is None:
        registered = previous
    elif parse_registration(original) is not None:
        registered, _ = setup.cement_edit(original, False, previous_groups)
        if baseline and previous_groups is None:
            template = Path(__file__).with_name('registration.p3d').read_bytes()
            if registered == template:
                registered = previous
    else:
        raise ValueError('无法核对当前资源注册，未还原汉化。请保留安装记录和备份。')
    with staging(game) as stage:
        changes = {CEMENT: small_file(stage, 'new-cement.p3d', registered) if registered is not None else (None, None)}
        support = state.get('runtime_support') or {}
        owned_files = [(ARCHIVE, state['archive_sha256']), (RUNTIME, support.get('sha256')), (STATE, before[STATE])]
        size = byte_total(baseline / BACKUP_FILE[name] for name, owned in owned_files
                          if prior[name] is not None and prior[name] != before[name] and before[name] in (None, owned))
        recheck = byte_total(game / name for name, owned in owned_files
                             if before[name] == owned and prior[name] != before[name])
        copy_end = 52 + 44 * size // (size + recheck) if size + recheck else 96
        advance = progress.phase(52, copy_end, '正在读取并校验备份', size, 'bytes')
        for name, owned in owned_files:
            if before[name] is not None and before[name] != owned:
                retained = True
                continue
            target = None
            if prior[name] is not None and prior[name] != before[name]:
                target = stage / ('restore-' + BACKUP_FILE[name])
                with (baseline / BACKUP_FILE[name]).open('rb') as src:
                    copy_verified(src, target, prior[name], advance)
            changes[name] = (target, prior[name])
        if baseline and prior[STATE] is not None:
            (baseline / 'restored-state.txt').write_text(prior[STATE], encoding='ascii')
        commit(game, stage, changes, before, progress, '正在还原文件和资源注册', copy_end)
    return ('已还原汉化。安装后被其他补丁替换的文件已保留。' if retained else '已还原汉化。'), 0


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument('action', choices=('install', 'restore'))
    p.add_argument('--game', required=True, type=Path)
    p.add_argument('--package', type=Path)
    p.add_argument('--ipc', action='store_true')
    p.add_argument('--accept-risk', action='store_true')
    args = p.parse_args(argv)
    def emit(kind, message):
        print((kind + '\t' if args.ipc else '') + message, flush=True)
    def confirm():
        if args.accept_risk:
            return True
        emit('warning', WARNING)
        answer = sys.stdin.readline().strip().casefold()
        return answer in ('yes', 'y', '是')
    def report(percent, message):
        emit('progress', f'{percent}\t{message}' if args.ipc else f'{percent}%  {message}')
    progress = InstallProgress(report)
    try:
        if not args.ipc:
            setup.ensure_game_closed()
        if args.action == 'install':
            if not args.package:
                p.error('--package is required')
            message, code = install(args.game.resolve(), args.package.resolve(), confirm, progress)
        else:
            message, code = restore(args.game.resolve(), progress)
    except Exception as error:
        message, code = str(error), 1
    if code == 0 and not args.ipc:
        progress.status(100, '操作完成')
    emit('result', message.replace('\r', ' ').replace('\n', ' '))
    return 0 if code == UNCHANGED and not args.ipc else code


if __name__ == '__main__':
    raise SystemExit(main())
