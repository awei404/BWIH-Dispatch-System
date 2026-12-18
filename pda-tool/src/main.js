// BOL 照片 → PDA：浏览器通过 WebUSB 直接和安卓 PDA 通信，不需要安装 adb 或任何程序。
import { Adb, AdbDaemonTransport } from '@yume-chan/adb';
import { AdbDaemonWebUsbDeviceManager } from '@yume-chan/adb-daemon-webusb';
import AdbWebCredentialStore from '@yume-chan/adb-credential-web';

const REMOTE_DIR = '/sdcard/Pictures/BOL';
const ALLOWED = /\.(jpe?g|png|webp|heic|pdf)$/i;

const $ = (id) => document.getElementById(id);
const statusEl = $('status');
const connectBtn = $('connect');
const pushBtn = $('push');
const fileInput = $('files');
const dropZone = $('drop');
const listEl = $('list');
const logEl = $('log');

const credentialStore = new AdbWebCredentialStore('BWIH BOL PDA');
let adb = null;
let files = [];

function setStatus(text, kind) {
    statusEl.textContent = text;
    statusEl.className = 'status ' + (kind || '');
}

function log(text, kind) {
    logEl.textContent = text;
    logEl.className = 'log ' + (kind || '');
}

function refreshButtons() {
    pushBtn.disabled = !adb || files.length === 0;
    connectBtn.textContent = adb ? '重新连接' : '连接 PDA';
}

function explain(error) {
    const message = String(error && error.message || error);
    if (error && error.name === 'DeviceBusyError' || /busy|claim|Unable to claim/i.test(message)) {
        return 'PDA 被电脑上的其他程序占用了（通常是 adb）。请关掉调度系统或终端里的 adb 后，重新插拔数据线再连接。';
    }
    if (/No device selected/i.test(message)) {
        return '没有选择 PDA。';
    }
    if (/disconnected|transfer|NetworkError/i.test(message)) {
        return 'PDA 连接断开了，请检查数据线后重新连接。';
    }
    return message;
}

async function openDevice(device) {
    setStatus('正在连接……如果 PDA 弹出「允许 USB 调试吗？」，请勾选「始终允许」并点「允许」。', 'wait');
    const connection = await device.connect();
    const transport = await AdbDaemonTransport.authenticate({
        serial: device.serial,
        connection,
        credentialStore,
    });
    adb = new Adb(transport);
    const model = (await shell('getprop ro.product.model')).trim() || device.serial;
    setStatus(`已连接：${model}`, 'ok');
    transport.disconnected.then(() => {
        adb = null;
        setStatus('PDA 已断开。插回数据线后点「连接 PDA」。', 'bad');
        refreshButtons();
    });
    refreshButtons();
}

async function connect(pickNew) {
    const manager = AdbDaemonWebUsbDeviceManager.BROWSER;
    if (!manager) {
        setStatus('这个浏览器不支持 USB 连接，请用 Chrome 或 Edge 打开本页面。', 'bad');
        return;
    }
    try {
        let device;
        if (!pickNew) {
            // 之前选过的 PDA 不用再弹选择框。
            [device] = await manager.getDevices();
        }
        if (!device) {
            device = await manager.requestDevice();
        }
        if (!device) {
            setStatus('没有选择 PDA。', 'bad');
            return;
        }
        await openDevice(device);
    } catch (error) {
        adb = null;
        setStatus(explain(error), 'bad');
        refreshButtons();
    }
}

async function shell(command) {
    return adb.subprocess.noneProtocol.spawnWaitText(command);
}

function quote(path) {
    return "'" + path.replace(/'/g, "'\\''") + "'";
}

async function mediaScan(path) {
    // 通知相册刷新：新照片马上可选，删掉的照片不留空白缩略图。
    await shell(`am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d ${quote('file://' + path)}`);
}

function safeName(name, index) {
    const dot = name.lastIndexOf('.');
    const ext = dot >= 0 ? name.slice(dot).toLowerCase() : '.jpg';
    const base = (dot >= 0 ? name.slice(0, dot) : name)
        .replace(/[^\w\u4e00-\u9fa5-]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 60) || 'BOL';
    const stamp = new Date().toISOString().slice(0, 19).replace(/[-:T]/g, '');
    return `BOL_${stamp}_${index + 1}_${base}${ext}`;
}

async function push() {
    if (!adb || files.length === 0) return;
    pushBtn.disabled = true;
    connectBtn.disabled = true;
    try {
        await shell(`mkdir -p ${quote(REMOTE_DIR)}`);

        // 1. 清空 PDA 上的旧 BOL，PDA 上只留这次推送的照片，选图时不会选错任务。
        log('正在清空 PDA 上的旧 BOL……', 'wait');
        const sync = await adb.sync();
        let removed = 0;
        try {
            const entries = await sync.readdir(REMOTE_DIR);
            for (const entry of entries) {
                if (entry.name === '.' || entry.name === '..') continue;
                const path = `${REMOTE_DIR}/${entry.name}`;
                await shell(`rm -f ${quote(path)}`);
                await mediaScan(path);
                removed += 1;
            }

            // 2. 推送这次选的照片。
            const now = Math.floor(Date.now() / 1000);
            for (let i = 0; i < files.length; i += 1) {
                const file = files[i];
                const path = `${REMOTE_DIR}/${safeName(file.name, i)}`;
                log(`正在推送 ${i + 1}/${files.length}：${file.name}`, 'wait');
                await sync.write({
                    filename: path,
                    file: file.stream(),
                    permission: 0o664,
                    mtime: now,
                });
                await mediaScan(path);
            }
        } finally {
            await sync.dispose();
        }
        log(`完成：已清空 ${removed} 张旧照片，推送 ${files.length} 张 BOL 到 PDA 的 Pictures/BOL。`, 'ok');
        files = [];
        renderList();
    } catch (error) {
        log('推送失败：' + explain(error), 'bad');
    } finally {
        connectBtn.disabled = false;
        refreshButtons();
    }
}

function addFiles(fileList) {
    const skipped = [];
    for (const file of fileList) {
        if (ALLOWED.test(file.name)) {
            files.push(file);
        } else {
            skipped.push(file.name);
        }
    }
    renderList();
    log(skipped.length ? '跳过不支持的文件：' + skipped.join('、') : '', skipped.length ? 'bad' : '');
}

function renderList() {
    listEl.innerHTML = '';
    files.forEach((file, index) => {
        const item = document.createElement('div');
        item.className = 'item';
        if (file.type.startsWith('image/') && !/heic/i.test(file.type)) {
            const img = document.createElement('img');
            img.src = URL.createObjectURL(file);
            item.appendChild(img);
        } else {
            const tag = document.createElement('div');
            tag.className = 'tag';
            tag.textContent = file.name.split('.').pop().toUpperCase();
            item.appendChild(tag);
        }
        const name = document.createElement('span');
        name.textContent = file.name;
        item.appendChild(name);
        const remove = document.createElement('button');
        remove.textContent = '×';
        remove.title = '移除';
        remove.onclick = () => { files.splice(index, 1); renderList(); };
        item.appendChild(remove);
        listEl.appendChild(item);
    });
    $('count').textContent = files.length ? `已选 ${files.length} 张` : '';
    refreshButtons();
}

connectBtn.onclick = () => connect(Boolean(adb));
pushBtn.onclick = push;
fileInput.onchange = () => { addFiles(fileInput.files); fileInput.value = ''; };
dropZone.ondragover = (e) => { e.preventDefault(); dropZone.classList.add('over'); };
dropZone.ondragleave = () => dropZone.classList.remove('over');
dropZone.ondrop = (e) => {
    e.preventDefault();
    dropZone.classList.remove('over');
    addFiles(e.dataTransfer.files);
};

if (!navigator.usb) {
    setStatus('这个浏览器不支持 USB 连接，请用 Chrome 或 Edge 打开本页面。', 'bad');
    connectBtn.disabled = true;
} else {
    // 打开页面时只自动连接以前选过的 PDA；第一次需要点按钮（浏览器要求）。
    AdbDaemonWebUsbDeviceManager.BROWSER.getDevices().then((devices) => {
        if (devices.length) {
            openDevice(devices[0]).catch((error) => { adb = null; setStatus(explain(error), 'bad'); refreshButtons(); });
        } else {
            setStatus('PDA 用数据线连接电脑后，点「连接 PDA」并在弹窗里选中它。', '');
        }
    });
}
refreshButtons();
