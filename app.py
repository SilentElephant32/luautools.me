from flask import Flask, request, jsonify, render_template
import subprocess
import tempfile
import os
import json
import base64
import platform
import stat
import shutil
from pathlib import Path

app = Flask(__name__)


# basically check if its on windows or linux (linux is the vps)
def get_stylua_path():
    base_dir = os.path.dirname(__file__)
    if platform.system() == 'Windows':
        path = os.path.join(base_dir, 'stylua', 'stylua.exe')
    else:
        path = os.path.join(base_dir, 'stylua', 'stylua')

    if not os.path.exists(path):
        return shutil.which("stylua") or path

    return path

# checks for windows or linux, and gets the paths for luau binaries
def get_luau_paths():
    base_dir = os.path.dirname(__file__)

    if platform.system() == 'Windows':
        paths = {
            'analyze': os.path.join(base_dir, 'luau', 'luau-analyze.exe'),
            'compile': os.path.join(base_dir, 'luau', 'luau-compile.exe'),
            'ast': os.path.join(base_dir, 'luau', 'luau-ast.exe'),
            'luau': os.path.join(base_dir, 'luau', 'luau.exe'),
        }
    else:
        paths = {
            'analyze': os.path.join(base_dir, 'luau', 'luau-analyze'),
            'compile': os.path.join(base_dir, 'luau', 'luau-compile'),
            'ast': os.path.join(base_dir, 'luau', 'luau-ast'),
            'luau': os.path.join(base_dir, 'luau', 'luau'),
        }

    if platform.system() != 'Windows':
        for name, path in paths.items():
            if not os.path.exists(path):
                fallback = shutil.which(f"luau-{name}") or shutil.which("luau")
                if fallback:
                    paths[name] = fallback

    return paths

# set it here
STYLUA_PATH = get_stylua_path()
LUAU_PATHS = get_luau_paths()

# we use render here to avoid strings of page html
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/runner')
def runner():
    return render_template('runner.html')

# makes a temp sandbox for luau code
def create_secure_temp_dir():
    temp_dir = tempfile.mkdtemp(prefix='stylua_sandbox_')
    
    if platform.system() != 'Windows':
        os.chmod(temp_dir, stat.S_IRWXU)
    
    return temp_dir

# code is ran on the back end because stylua is a binary thing not a javascrip program
@app.route('/format', methods=['POST'])
def format_code():
    temp_dir = None
    try:
        data = request.get_json()
        if not data or 'code' not in data:
            return jsonify({'error': 'No code provided'}), 400
        
        try:
            encoded_code = data['code']
            missing_padding = len(encoded_code) % 4
            if missing_padding:
                encoded_code += '=' * (4 - missing_padding)
            
            decoded_bytes = base64.b64decode(encoded_code)
            try:
                code = decoded_bytes.decode('utf-8')
            except UnicodeDecodeError:
                code = decoded_bytes.decode('latin-1')
                
        except Exception as e:
            return jsonify({'error': f'Invalid encoded code: {str(e)}'}), 400
        
        temp_dir = create_secure_temp_dir()
        temp_file_path = os.path.join(temp_dir, 'input.lua')
        
        with open(temp_file_path, 'w', encoding='utf-8', errors='replace') as temp_file:
            temp_file.write(code)
        
        if platform.system() != 'Windows':
            os.chmod(temp_file_path, stat.S_IRUSR | stat.S_IWUSR)
        
        stylua_cmd = [
            STYLUA_PATH,
            '--stdin-filepath', temp_file_path,
            '-'
        ]
        
        # call the stylua program
        result = subprocess.run(
            stylua_cmd,
            input=code,
            text=True,
            capture_output=True,
            timeout=15,
            cwd=temp_dir,
            encoding='utf-8',
            errors='replace',
            **({
                'preexec_fn': lambda: (
                    os.setuid(os.getuid()) if platform.system() != 'Windows' and os.getuid() == 0
                    else None
                )
            } if platform.system() != 'Windows' else {})
        )
        
        if result.returncode == 0:
            formatted_code = result.stdout
            encoded_output = base64.b64encode(formatted_code.encode('utf-8', errors='replace')).decode('ascii')
            return jsonify({
                'success': True,
                'formatted_code': encoded_output
            })
        else:
            error_message = result.stderr if result.stderr else 'Unknown formatting error'
            return jsonify({
                'success': False,
                'error': error_message.strip()
            })
            
    except subprocess.TimeoutExpired:
        return jsonify({'error': 'Formatting timeout - code took too long to process'}), 408
    except FileNotFoundError:
        return jsonify({'error': f'StyLua executable not found at {STYLUA_PATH}'}), 500
    except Exception as e:
        return jsonify({'error': f'Server error: {str(e)}'}), 500
    finally:
        if temp_dir and os.path.exists(temp_dir):
            try:
                shutil.rmtree(temp_dir)
            except Exception as e:
                print(f"Warning: Failed to cleanup temp directory {temp_dir}: {e}")

# code runner on the backend because there is no luau compiler in javascript
@app.route('/luau', methods=['POST'])
def luau_operation():
    temp_dir = None
    try:
        data = request.get_json()
        if not data or 'code' not in data:
            return jsonify({'error': 'No code provided'}), 400
        
        operation = data.get('operation', 'analyze')
        if operation not in ['analyze', 'compile', 'ast']:
            return jsonify({'error': 'Invalid operation. Must be: analyze, compile, or ast'}), 400
        
        try:
            encoded_code = data['code']
            missing_padding = len(encoded_code) % 4
            if missing_padding:
                encoded_code += '=' * (4 - missing_padding)
            
            decoded_bytes = base64.b64decode(encoded_code)
            try:
                code = decoded_bytes.decode('utf-8')
            except UnicodeDecodeError:
                code = decoded_bytes.decode('latin-1')
                
        except Exception as e:
            return jsonify({'error': f'Invalid encoded code: {str(e)}'}), 400
        
        temp_dir = create_secure_temp_dir()
        temp_file_path = os.path.join(temp_dir, 'input.luau')
        
        with open(temp_file_path, 'w', encoding='utf-8', errors='replace') as temp_file:
            temp_file.write(code)
        
        if platform.system() != 'Windows':
            os.chmod(temp_file_path, stat.S_IRUSR | stat.S_IWUSR)
        
        luau_executable = LUAU_PATHS[operation]
        
        if operation == 'analyze':
            luau_cmd = [luau_executable, '--annotate', temp_file_path]
        elif operation == 'compile':
            luau_cmd = [luau_executable, 'binary', temp_file_path]
        elif operation == 'ast':
            luau_cmd = [luau_executable, '--ast', temp_file_path]
        
        # again call the binary file to run the luau and give the output
        result = subprocess.run(
            luau_cmd,
            text=True,
            capture_output=True,
            timeout=15,
            cwd=temp_dir,
            encoding='utf-8',
            errors='replace',
            **({
                'preexec_fn': lambda: (
                    os.setuid(os.getuid()) if platform.system() != 'Windows' and os.getuid() == 0
                    else None
                )
            } if platform.system() != 'Windows' else {})
        )
        
        # error handling for luau operations
        if result.returncode == 0:
            output = result.stdout if result.stdout else 'Operation completed successfully'
            encoded_output = base64.b64encode(output.encode('utf-8', errors='replace')).decode('ascii')
            return jsonify({
                'success': True,
                'operation': operation,
                'output': encoded_output,
                'stderr': result.stderr if result.stderr else None
            })
        else:
            error_message = result.stderr if result.stderr else f'Luau {operation} operation failed'
            return jsonify({
                'success': False,
                'operation': operation,
                'error': error_message.strip(),
                'stdout': result.stdout if result.stdout else None
            })
            
    except subprocess.TimeoutExpired:
        return jsonify({'error': f'Luau {operation} timeout - operation took too long to process'}), 408
    except FileNotFoundError:
        return jsonify({'error': f'Luau executable not found for {operation} operation'}), 500
    except Exception as e:
        return jsonify({'error': f'Server error: {str(e)}'}), 500
    finally:
        if temp_dir and os.path.exists(temp_dir):
            try:
                shutil.rmtree(temp_dir)
            except Exception as e:
                print(f"Warning: Failed to cleanup temp directory {temp_dir}: {e}")

# main code runner
@app.route('/run', methods=['POST'])
def run_code():
    temp_dir = None
    try:
        data = request.get_json()
        if not data or 'code' not in data:
            return jsonify({'error': 'No code provided'}), 400
        
        try:
            encoded_code = data['code']
            missing_padding = len(encoded_code) % 4
            if missing_padding:
                encoded_code += '=' * (4 - missing_padding)
            
            decoded_bytes = base64.b64decode(encoded_code)
            try:
                code = decoded_bytes.decode('utf-8')
            except UnicodeDecodeError:
                code = decoded_bytes.decode('latin-1')
                
        except Exception as e:
            return jsonify({'error': f'Invalid encoded code: {str(e)}'}), 400
        
        temp_dir = create_secure_temp_dir()
        temp_file_path = os.path.join(temp_dir, 'script.luau')
        
        with open(temp_file_path, 'w', encoding='utf-8', errors='replace') as temp_file:
            temp_file.write(code)
        
        if platform.system() != 'Windows':
            os.chmod(temp_file_path, stat.S_IRUSR | stat.S_IWUSR)
        
        luau_executable = LUAU_PATHS['luau']
        luau_cmd = [luau_executable, temp_file_path]
        
        # use subprocess to run the exe / binary
        result = subprocess.run(
            luau_cmd,
            text=True,
            capture_output=True,
            timeout=10,
            cwd=temp_dir,
            encoding='utf-8',
            errors='replace',
            **({
                'preexec_fn': lambda: (
                    os.setuid(os.getuid()) if platform.system() != 'Windows' and os.getuid() == 0
                    else None
                )
            } if platform.system() != 'Windows' else {})
        )
        
        # error handling and outputting
        output_parts = []
        if result.stdout:
            output_parts.append(result.stdout.strip())
        if result.stderr:
            output_parts.append(f"Error: {result.stderr.strip()}")
        
        combined_output = '\n'.join(output_parts) if output_parts else ''
        
        if result.returncode == 0:
            encoded_output = base64.b64encode(combined_output.encode('utf-8', errors='replace')).decode('ascii') if combined_output else None
            return jsonify({
                'success': True,
                'output': encoded_output,
                'returncode': result.returncode
            })
        else:
            error_message = result.stderr if result.stderr else f'Program exited with code {result.returncode}'
            return jsonify({
                'success': False,
                'error': error_message.strip(),
                'output': base64.b64encode(result.stdout.encode('utf-8', errors='replace')).decode('ascii') if result.stdout else None,
                'returncode': result.returncode
            })
            
    except subprocess.TimeoutExpired:
        return jsonify({'error': 'Code execution timeout - program took too long to execute (10s limit)'}), 408
    except FileNotFoundError:
        return jsonify({'error': f'Luau executable not found at {LUAU_PATHS["luau"]}'}), 500
    except Exception as e:
        return jsonify({'error': f'Server error: {str(e)}'}), 500
    finally:
        if temp_dir and os.path.exists(temp_dir):
            try:
                shutil.rmtree(temp_dir)
            except Exception as e:
                print(f"Warning: Failed to cleanup temp directory {temp_dir}: {e}")

# main entry point
if __name__ == '__main__':
    print("Starting Luau/Lua Tools Server...")
    print("Platform:", platform.system())
    print("Server available at: http://localhost:5000")
    print("")
    print("Endpoints:")
    print("   POST /format")
    print("   POST /luau")
    print("   POST /run")
    print("   GET /runner")
    print("")
    
    # Bind to all interfaces for development
    app.run(host="0.0.0.0", port=5000, debug=True)