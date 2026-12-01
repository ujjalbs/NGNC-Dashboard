import os
import sys
import time
import paramiko

# Enforce UTF-8 encoding on standard output to prevent Windows console encoding crashes
try:
    sys.stdout.reconfigure(encoding='utf-8')
except AttributeError:
    pass

def run_remote_command(ssh, cmd):
    print(f"Executing: {cmd}")
    stdin, stdout, stderr = ssh.exec_command(cmd)
    
    out_lines = []
    while not stdout.channel.exit_status_ready():
        if stdout.channel.recv_ready():
            chunk = stdout.channel.recv(1024).decode('utf-8', errors='ignore')
            sys.stdout.write(chunk)
            sys.stdout.flush()
            out_lines.append(chunk)
        time.sleep(0.1)
    
    # Read remaining output
    remaining = stdout.read().decode('utf-8', errors='ignore')
    sys.stdout.write(remaining)
    sys.stdout.flush()
    out_lines.append(remaining)
    
    exit_status = stdout.channel.recv_exit_status()
    print(f"Exit code: {exit_status}\n")
    return exit_status, "".join(out_lines)

def sftp_mkdir_safe(sftp, path):
    try:
        sftp.mkdir(path)
    except IOError:
        pass

def sftp_upload_dir(sftp, local_dir, remote_dir, uploaded_files=None):
    if uploaded_files is None:
        uploaded_files = []
    sftp_mkdir_safe(sftp, remote_dir)
    for entry in os.listdir(local_dir):
        if entry in ['.git', '__pycache__', 'node_modules', 'auth_state', 'venv', '.tools', 'desktop_app', 'android_app', 'builds', 'deploy.py', 'deploy.log', 'run.bat', 'test_app.py', 'connect-server.bat', 'deploy-server.bat', 'ssh-server.bat', '.ngnc_secret', '.agents', '.system_generated', 'task.md', 'walkthrough.md', 'implementation_plan.md', 'PulseTrace.exe', 'ping-monitor.exe', 'Ping-monitor.zip', 'server.log', 'server.err.log', 'bridge.log', 'bridge.err.log', 'lid_map.json', 'app.log', 'app_ssl.log', 'app.err.log', 'app.pid', 'ping-monitor.pid', 'wa-bridge.pid', 'tasks.db-wal', 'tasks.db-shm', 'ncss_tasks.db-wal', 'ncss_tasks.db-shm', 'projects.db-wal', 'projects.db-shm', 'duty_roster.db-wal', 'duty_roster.db-shm', 'engineer_breaks.db-wal', 'engineer_breaks.db-shm', 'whatsapp_ops.db-wal', 'whatsapp_ops.db-shm', 'backups', 'VLAN Search.exe_extracted', 'extracted_vlan_search'] or entry.endswith(('.exe', '.pid', '.apk', '.db-wal', '.db-shm')) or entry.startswith('VLAN Search'):
            continue
        local_path = os.path.join(local_dir, entry)
        remote_path = remote_dir + '/' + entry
        
        if os.path.isdir(local_path):
            sftp_upload_dir(sftp, local_path, remote_path, uploaded_files)
        else:
            if entry in ['tasks.xlsx', 'tasks.db', 'ncss_tasks.db', 'projects.db', 'duty_roster.db', 'engineer_breaks.db', 'whatsapp_ops.db', 'customer_tracker_data.json']:
                try:
                    sftp.stat(remote_path)
                    print(f"--> Skipping upload of {entry} (remote database already exists and will be preserved)")
                    continue
                except IOError:
                    pass
            
            local_stat = os.stat(local_path)
            should_upload = True
            try:
                remote_stat = sftp.stat(remote_path)
                is_web_file = 'static' in local_path or entry.endswith(('.html', '.js', '.css', '.py'))
                if not is_web_file and remote_stat.st_size == local_stat.st_size and int(remote_stat.st_mtime) == int(local_stat.st_mtime):
                    should_upload = False
            except IOError:
                pass
                
            if should_upload:
                print(f"--> Uploading {local_path} -> {remote_path}")
                sftp.put(local_path, remote_path)
                try:
                    sftp.utime(remote_path, (int(local_stat.st_atime), int(local_stat.st_mtime)))
                except Exception:
                    pass
                uploaded_files.append(entry)
            else:
                print(f"--> Skipping {entry} (no changes detected)")
    return uploaded_files

def sync_latest_release_binaries(sftp, remote_dir):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    builds_dir = os.path.join(base_dir, 'builds')
    ver_path = os.path.join(base_dir, 'VERSION')
    ver = open(ver_path, 'r', encoding='utf-8').read().strip().lstrip('v') if os.path.exists(ver_path) else ''
    remote_rel_dir = remote_dir + '/app_releases'
    sftp_mkdir_safe(sftp, remote_rel_dir)

    targets = []
    if ver:
        for fname in (f"NGNC-Dashboard-Desktop-v{ver}.exe", f"NGNC-Dashboard-Android-v{ver}.apk"):
            lp = os.path.join(builds_dir, fname)
            if os.path.isfile(lp):
                targets.append((fname, lp))

    if not targets:
        print("--> No version-matched Desktop/Android binaries found in builds/ yet (skipping app_releases upload)")
        return

    keep_names = {f for f, _ in targets}
    try:
        for existing in sftp.listdir(remote_rel_dir):
            if existing not in keep_names:
                try:
                    sftp.remove(remote_rel_dir + '/' + existing)
                    print(f"--> Removed old remote installer: app_releases/{existing}")
                except Exception:
                    pass
    except Exception:
        pass

    for fname, lp in targets:
        rp = remote_rel_dir + '/' + fname
        lstat = os.stat(lp)
        need_up = True
        try:
            rstat = sftp.stat(rp)
            if rstat.st_size == lstat.st_size:
                need_up = False
        except IOError:
            pass
        if need_up:
            print(f"--> Uploading latest installer builds/{fname} -> {rp}")
            sftp.put(lp, rp)
        else:
            print(f"--> Skipping app_releases/{fname} (already up to date)")


def main():
    host = '203.76.96.218'
    port = 30222
    username = 'subrata'
    password = 'Ai@Link3@2050'
    key_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.tools', 'ssh', 'ngnc_server_ed25519')
    use_key = os.path.exists(key_path)
    
    print(f"Connecting to remote server {host}:{port} as {username} ({'SSH key' if use_key else 'password'})...")
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    
    try:
        if use_key:
            ssh.connect(host, port=port, username=username, key_filename=key_path, timeout=15, allow_agent=False, look_for_keys=False)
        else:
            ssh.connect(host, port=port, username=username, password=password, timeout=15)
        print("Connected successfully!")
        
        # 1. Create target deployment directory
        remote_dir = '/home/subrata/task-manager'
        print(f"Creating remote deployment directory: {remote_dir}")
        run_remote_command(ssh, f"mkdir -p {remote_dir}")
        
        # 2. Open SFTP and upload files
        print("Starting file upload via SFTP...")
        sftp = ssh.open_sftp()
        uploaded_files = sftp_upload_dir(sftp, '.', remote_dir)
        sync_latest_release_binaries(sftp, remote_dir)
        sftp.close()
        print("File upload completed!")

        # Docker Compose is disabled due to environment limitations. Running directly as native system daemon.
        docker_run_success = False
        
        if not docker_run_success:
            print("\n-----------------------------------------------------------")
            print("FALLBACK: Launching application as native system daemon...")
            print("-----------------------------------------------------------")
            
            # Install python requirements globally only if requirements.txt was updated
            if 'requirements.txt' in uploaded_files:
                print("Installing python requirements on remote host...")
                run_remote_command(ssh, f"python3 -m pip install -r {remote_dir}/requirements.txt --break-system-packages")
            else:
                print("Skipping requirements installation (no changes detected in requirements.txt)")
            
            # Install npm dependencies for ping-monitor if needed
            print("Checking ping-monitor dependencies on remote host...")
            run_remote_command(ssh, f"cd {remote_dir}/ping-monitor && npm install --omit=dev")

            # Ensure portable Node 22+ is available for whatsapp-bridge (@whiskeysockets/baileys requires Node >=20)
            print("Ensuring Node 22 runtime and dependencies for whatsapp-bridge...")
            node22_cmd = (
                f"mkdir -p {remote_dir}/.tools && "
                f"if [ ! -x {remote_dir}/.tools/node/bin/node ]; then "
                "curl -fsSL https://nodejs.org/dist/v22.14.0/node-v22.14.0-linux-x64.tar.xz -o /tmp/node22.tar.xz && "
                f"rm -rf {remote_dir}/.tools/node && mkdir -p {remote_dir}/.tools/node && "
                f"tar -xJf /tmp/node22.tar.xz -C {remote_dir}/.tools/node --strip-components=1 && rm -f /tmp/node22.tar.xz; "
                "fi && "
                f"export PATH={remote_dir}/.tools/node/bin:$PATH && "
                f"cd {remote_dir}/whatsapp-bridge && npm install --omit=dev"
            )
            run_remote_command(ssh, node22_cmd)
            
            # Write start.sh helper script (HTTP on 9000 for upstream proxy + Self-Signed HTTPS on 9443 + WA Bridge on 3050)
            start_script = (
                "#!/bin/bash\n"
                "echo 'Stopping any existing Task Manager, PulseTrace & WhatsApp Bridge processes...'\n"
                "pkill -f 'python3 /home/subrata/task-manager/app.py' 2>/dev/null || true\n"
                "pkill -f 'gunicorn' 2>/dev/null || true\n"
                "pkill -f 'node server.js' 2>/dev/null || true\n"
                "pkill -f '/home/subrata/task-manager/.tools/node/bin/node server.js' 2>/dev/null || true\n"
                "for i in $(seq 1 15); do\n"
                "  if ! ss -tln 2>/dev/null | grep -qE ':(9000|9443|3000|3050)\\b'; then break; fi\n"
                "  sleep 1\n"
                "done\n"
                "pkill -9 -f 'gunicorn' 2>/dev/null || true\n"
                "sleep 1\n"
                "echo 'Starting PulseTrace diagnostic daemon on port 3000...'\n"
                "cd /home/subrata/task-manager/ping-monitor && setsid node server.js </dev/null >/home/subrata/task-manager/ping-monitor/server.log 2>&1 &\n"
                "echo 'Starting NGNC WhatsApp Bridge (Baileys) on port 3050...'\n"
                "if [ -x /home/subrata/task-manager/.tools/node/bin/node ]; then\n"
                "  cd /home/subrata/task-manager/whatsapp-bridge && NGNC_FLASK_URL=http://127.0.0.1:9000 setsid /home/subrata/task-manager/.tools/node/bin/node server.js </dev/null >/home/subrata/task-manager/whatsapp-bridge/bridge.log 2>&1 &\n"
                "fi\n"
                "cd /home/subrata/task-manager\n"
                "echo 'Starting Task Manager HTTP (4 workers, 2 threads) on port 9000...'\n"
                "setsid python3 -m gunicorn --workers=4 --threads=2 --bind=0.0.0.0:9000 app:app </dev/null >/home/subrata/task-manager/app.log 2>&1 &\n"
                "if [ -f /home/subrata/task-manager/ssl/server.crt ] && [ -f /home/subrata/task-manager/ssl/server.key ]; then\n"
                "  echo 'Starting Task Manager HTTPS (2 workers, 2 threads) on port 9443...'\n"
                "  setsid python3 -m gunicorn --certfile=/home/subrata/task-manager/ssl/server.crt --keyfile=/home/subrata/task-manager/ssl/server.key --workers=2 --threads=2 --bind=0.0.0.0:9443 app:app </dev/null >/home/subrata/task-manager/app_ssl.log 2>&1 &\n"
                "fi\n"
                "sleep 3\n"
                "echo 'All services started.'\n"
            )
            
            print("Writing start.sh control script...")
            sftp = ssh.open_sftp()
            with sftp.file(f"{remote_dir}/start.sh", "w") as f:
                f.write(start_script)
            sftp.close()
            
            # Run quick links database migration script
            print("Running quick links database migration on remote host...")
            run_remote_command(ssh, f"cd {remote_dir} && python3 migrate_quick_links.py")
            
            run_remote_command(ssh, f"chmod +x {remote_dir}/start.sh")
            
            # Pre-flight validation BEFORE stopping any running service (guarantees zero downtime on syntax/DB errors)
            print("Running pre-flight syntax & database init check on remote host...")
            chk_code, _ = run_remote_command(
                ssh,
                f"cd {remote_dir} && python3 -m py_compile app.py database.py whatsapp_classifier.py && python3 -c \"import database; database.init_db()\"",
            )
            if chk_code != 0:
                print("\nABORTING restart: pre-flight validation failed. Existing services remain untouched!")
                sys.exit(1)

            print("Executing start.sh (detached)...")
            run_remote_command(
                ssh,
                f"nohup {remote_dir}/start.sh </dev/null >{remote_dir}/start.log 2>&1 & sleep 6; cat {remote_dir}/start.log || true",
            )
            
            # Reconnect SSH if closed during service restart
            try:
                ssh.exec_command("echo ping")
            except Exception:
                print("Re-establishing SSH connection for verification...")
                if use_key:
                    ssh.connect(host, port=port, username=username, key_filename=key_path, timeout=30, allow_agent=False, look_for_keys=False)
                else:
                    ssh.connect(host, port=port, username=username, password=password, timeout=30)

            # Verify connectivity with retries for Gunicorn startup
            print("Verifying HTTP (9000) and HTTPS (9443)...")
            verified = False
            use_https = os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ssl', 'server.crt'))
            verify_cmd = "curl -fsSI http://127.0.0.1:9000/ >/dev/null"
            if use_https:
                verify_cmd += " && curl -fsSI --cacert /home/subrata/task-manager/ssl/server.crt https://127.0.0.1:9443/ >/dev/null"
            for attempt in range(1, 6):
                time.sleep(3)
                verify_code, _ = run_remote_command(ssh, verify_cmd)
                if verify_code == 0:
                    verified = True
                    break
                print(f"Attempt {attempt}/5 failed, retrying in 3s...")
            
            if verified:
                print("\nNative service fallback deployment completed successfully!")
            else:
                print("\nError verifying port 9000/9443 interface after 5 attempts.")
                sys.exit(1)
        
        print(f"\nDeployment completed successfully! HTTP: http://{host}:9000 | HTTPS: https://{host}:9443")
        
    except Exception as e:
        print(f"Deployment failed: {e}")
        sys.exit(1)
    finally:
        ssh.close()

if __name__ == '__main__':
    main()
