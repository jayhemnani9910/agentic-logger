"""
OCR Agent - Extract text from images
"""
import errno
import hashlib
import io
import os
import re
import subprocess
from datetime import datetime
from typing import Optional, Dict, Any

SENSITIVE_PLACEHOLDER = "[SENSITIVE_CONTENT_FILTERED]"

# Docker compose fills in a $HOME in .env too, and both must mean the same folder
IMAGE_DIR = os.path.expanduser(os.path.expandvars(
    os.getenv('IMAGE_DIR') or '~/.local/share/agentic_logger/images'))

# Name ending of an empty file next to an image whose event is not saved yet
UNSAVED = '.unsaved'

# Window fields that go through the filter, as the copied text does
WINDOW_FIELDS = ('window_title', 'application', 'url')

# Runs on every copy of any size, so gaps are bounded: an open .* takes minutes on a long line
SENSITIVE_PATTERNS = [
    re.compile(pattern, re.IGNORECASE) for pattern in (
        # Also the end of names like PGPASSWORD, POSTGRES_PASSWORD or AWS_SECRET_ACCESS_KEY;
        # pwd only as a whole word, so OLDPWD=/home/me is kept
        r"((?:\b|(?<=_))pwd|_pass|password|passwd|passphrase|secret|token|api[_-]?key|private[_-]?key"
        r"|access[_-]?token|access[_-]?key|secret[_-]?key(?:[_-]?base)?)"
        r"\b[\"']?\s*[:=]\s*\S+",  # also quoted keys, as in JSON
        r"(?-i:\b(?:[A-Z0-9_]*_)?(?:PASS|KEY)=[^\s=]+)",  # PASS=, STRIPE_KEY=, only in capitals: sort(key=len) is code
        # --password hunter2, but not $PASSWORD, <password> or a sentence about the flag
        r"\s--?[a-z-]*(?:password|passwd|passphrase|token|secret|api-?key)\s+[\"']?"
        r"(?!(?:flag|option|argument|parameter|to|is|are|and|or|if|for|as|in|with|from|instead)\b)[^\s$<\"'-]",
        r"(?-i:\b[A-Z0-9_]{0,60}(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|PRIVATE_KEY|ACCESS_KEY)_[A-Z0-9_]{1,60}="
        r"(?!\d{1,6}\b)[^\s=]+)",  # DB_PASSWORD_PROD=, but not TOKEN_LIMIT=4096
        r"\bpass=[^\s=]+",  # mount -o username=me,pass=hunter2
        # -p in small letters: -P is a port, and so is -p 3306:3306. The gap ends where the next command starts
        r"\b(?:mysql\w*|mariadb)\b[^\n;&|]{0,300}\s(?-i:-p)(?!\d+:\d)[^\s<-]",  # after a space it is the database
        r"\bsshpass\b[^\n;&|]{0,300}\s(?-i:-p)\s*[^\s<-]",
        r"\b(?:docker|podman|buildah|skopeo|nerdctl|helm|oras|crane|regctl|az|oc|cf|ibmcloud)\b[^\n;&|]{0,100}\slogin(?=\s)[^\n;&|]{0,300}"
        r"\s(?-i:-p)[\s=]*(?!\d+:\d)[^\s$-]",  # docker login -u me -p hunter2
        r"\bredis-cli\b[^\n;&|]{0,300}\s(?-i:-a)\s*[^\s$-]",
        r"\s-pass(?:in|out)?\s+pass:\S",  # openssl
        r"\bopenssl\s+(?:enc|aes|des)\S{0,30}\s[^\n;&|]{0,300}(?<=\s)-k\s+[^\s$-]",
        # The other tools that take a password on the command line, each by its own flag
        r"(?<![\w.])(?:zip|unzip|sqlcmd|bcp)\b[^\n;&|]{0,300}\s(?-i:-[a-zA-Z]{0,8}P)\s*[^\s$-]",
        r"(?<![\w.])(?:7z[arz]?\b[^\n;&|]{0,300}\s(?-i:-p)|twine\b[^\n;&|]{0,300}\s(?-i:-p)\s+)[^\s$-]",
        r"\bldap(?:search|modify|add|delete|passwd|whoami)\b[^\n;&|]{0,300}\s(?-i:-w)\s*[^\s$-]",
        r"\b(?:smbclient|rpcclient|smbget)\b[^\n;&|]{0,300}\s(?-i:-U)\s*[^\s%]{1,60}%[^\s$]",
        r"\bhtpasswd\b[^\n;&|]{0,60}\s(?-i:-[a-zA-Z]{0,8}b[a-zA-Z]{0,8})\s",
        r"\brabbitmqctl\b[^\n;&|]{0,100}\s(?:add_user|change_password)\s+\S{1,100}\s+[^\s$]",
        r"\bansible-vault\s+encrypt_string\s+[^\s$]",
        r"\bnmcli\b[^\n;&|]{0,300}\s(?:password|\S{0,60}\.psk)\s+[^\s$]",
        r"\bwpa_passphrase\s+\S{1,60}\s+[^\s$]",
        r"\bnet\s+user\s+\S{1,60}\s+[^\s/*]\S{0,100}\s+/add\b",
        r"\b(?:echo|printf)\s[^\n|]{0,300}\|\s*(?:sudo\s+(?:-\S{1,20}\s+){0,5}(?-i:-[a-zA-Z]{0,8}S)\b|(?:sudo\s+)?chpasswd\b)",
        # echo hunter2 | docker login --password-stdin, but not echo "$TOKEN" |
        r"\b(?:echo|printf)\s(?!\s{0,9}(?:-\w{1,3}\s{1,9}|[\"']?%s(?:\\n)?[\"']?\s{1,9}){0,2}\"?[$`])(?:(?!&&|;\s)[^\n|]){1,300}\|[^\n|]{0,300}"
        r"\s--pass(?:word|phrase)-(?:stdin|fd)\b",
        r"\s--pass(?:word|phrase)-(?:stdin|fd)\b[^\n;&|]{0,300}<<<\s{0,5}(?:'[^\s']|\"?[^\s$`\"'])",
        r":_(?:authToken|auth|password)\s+[^\s$]",  # npm config set
        r"<(?:password|passwd|secret|token|api[_-]?key)>[^\s<$][^<]{0,300}</",  # XML, but not <password> in a usage text
        r"\b(?:contraseña|passwort|kennwort|mot de passe|senha|wachtwoord|hasło)\s*[:=]\s*\S",
        r"\bpass(?:word|code|phrase)\s+is\s*:?\s*(?=\S{0,60}\d)\S{4,}",  # is hunter2, but not is required
        r"\baws\s+configure\s+set\s+\S{0,60}(?:secret|token|key)\S{0,60}\s+[^\s$]",
        r"\bbearer\s+[a-z0-9._~+/-]{10,}",
        r"\bauthorization[\"']?\s*[:=]\s*[\"']?(?:basic|token|digest|apikey)\s+\S+",
        r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----",
        r"\bPrivate-Lines:\s*\d",  # PuTTY
        r"\b(credit card|ssn|social security)\b",
        r"\b(sk-[a-z0-9_-]{20,}|gh[pousr]_[a-z0-9]{36}|github_pat_[a-z0-9_]{20,}|A[KS]IA[0-9A-Z]{16})\b",
        # Stripe, Slack, GitLab, Google, npm, Hugging Face, SendGrid, PyPI
        r"\b([sr]k_(?:live|test)_[a-z0-9]{16,}|xox[a-z]-[a-z0-9-]{10,}|glpat-[a-z0-9_-]{16,}|AIza[a-z0-9_-]{35}"
        r"|npm_[a-z0-9]{36}|(?-i:hf_[a-zA-Z0-9]{30,})|(?-i:SG\.[\w-]{16,}\.[\w-]{16,})|pypi-[a-z0-9_-]{50,})",
        # age, DigitalOcean, webhook signing keys, Shopify, Telegram bots
        r"(\bAGE-SECRET-KEY-1[a-z0-9]{50,}|\bdo[opr]_v1_[a-f0-9]{64}|\bwhsec_[a-z0-9+/]{20,}|\bshp(?:at|ca|pa|ss)_[a-f0-9]{32}"
        r"|(?<!\d)\d{8,10}:AA[a-z0-9_-]{33})",
        # Links that are a key by themselves: chat webhooks and signed storage links
        r"\bhooks\.slack\.com/(?:services|workflows)/T\w+/|\bdiscord(?:app)?\.com/api/webhooks/\d+/",
        r"[?&](?:sig|signature|x-amz-signature)=[a-z0-9%+/_-]{20,}",
        r"\beyJ[a-z0-9_-]{8,}\.eyJ[a-z0-9_-]{8,}\.",  # JSON web token
        r"\b[a-z][a-z0-9+.-]{0,30}://[^\s:/@]*:[^\s/@]+@",  # user:password@ in a URL
        r"\b(curl|wget)\b.{0,300}\s(-u|--user)[\s=]{0,5}[^\s:]{0,200}:\S+",  # curl -u user:password, not docker -u 1000:1000
    )
]

# In text read from a picture, long random keys have wrong letters and spaces in them, so how they begin must do, with
# a digit or mixed capitals soon after, as pages about keys name the beginnings alone. A capital I may be read as l, 1 or |
KEY_BEGINNINGS = re.compile(
    r'\bgh[pousr]_\s?(?=\S{0,9}(?:\d|[a-z][A-Z]|[A-Z]{2}))(?:\S\s?){4}|\bgithub\s?_?\s?pat_\s?(?=\w{0,12}(?:\d|[a-z][A-Z]|[A-Z]{2}))\w{8}|\bsk\s?-\s?(?:ant|proj)\s?-(?=[\S ]{0,14}(?:\d|[a-z][A-Z]|[A-Z]{2}))\s?\S'
    r'|\bsk-[A-Za-z0-9]{16}|\bg\s?l\s?pat\s?-\s?(?!GitLab)(?=\S{0,15}(?:\d|[a-z][A-Z]|[A-Z]{2}))\S{6}'
    r'|\bAK[I1l|T]{1,2}A(?:[A-Z0-9]{6}|\s(?=[A-Z]{0,9}\d)[A-Z0-9]{6})|\bAS[I1l|]A[A-Z0-9]{8}|\bA[I1l|T]{1,2}za\s?[S5$]\s?[yYvV]'
    r'|\bey(?: ?[J3] ?|[})\]|])(?=\w{0,12}(?:\d|[a-z][A-Z]|[A-Z]{2}))\w{6}|\b[sr]k[_ ](?:[Ll]ive|[Tt]est)[_ ](?=\w{0,9}(?:\d|[a-z][A-Z]|[A-Z]{2}))\w{4}'
    r'|\bx[o0]{1,2}x[a-z]\s?-\s?\w{6}|\b[Nn]pm_(?=[a-z]{0,9}[A-Z0-9])\S{8}|\bhf_(?=[a-z]{0,9}[A-Z0-9])\S{8}'
    r'|\bSG\.\s?(?:(?=\S{0,12}\d)[\w@-]{12}|\w{16})|\bpypi-Ag|\b(?:do[opr]_v1|whsec|shp(?:at|ca|pa|ss))_\w{6}|\bAGE-SECRET-KEY-1'
    r'|\bAP[I1lL|][_-]?KEY\s*[=:]\s*\S{6}')

# 15 or 16 digits starting like a payment card, in one run or in the groups printed on it. Any of the spaces may be
# missing, as in text read from a picture
CARD_NUMBER = re.compile(r'(?<![\w.-])(?:[2-6]\d{3}(?:(?: ?\d{4}){3}|(?:-\d{4}){3})'
                         r'|3[47]\d{2}(?: ?\d{6} ?|-\d{6}-)\d{5})(?![\w-]|\.\d)')


# A line of a key pasted into the terminal: a bash without the hook writes each line to its history like a command.
# Not the path of a program
KEY_LINE = re.compile(r'(?!/[a-z]+/)(?=.*[a-z])(?=.*[A-Z])(?=.*\d)[A-Za-z0-9+/=]{48,80}')


def _has_card_number(text: str) -> bool:
    """True for a number with a valid card check digit (Luhn), so most other long numbers are kept"""
    for match in CARD_NUMBER.finditer(text):
        digits = [int(char) for char in match.group() if char.isdigit()][::-1]
        if sum(digits[::2] + [sum(divmod(2 * digit, 10)) for digit in digits[1::2]]) % 10 == 0:
            return True
    return False


def filter_sensitive_content(text: str) -> str:
    """Replace the whole text when it looks like it holds a credential"""
    one_line = re.sub(r'\\\r?\n', ' ', text)  # A command split over lines with backslashes
    if any(pattern.search(one_line) for pattern in SENSITIVE_PATTERNS) or _has_card_number(text):
        return SENSITIVE_PLACEHOLDER
    return text


def filter_command(command: str) -> str:
    """The same for a shell command"""
    return SENSITIVE_PLACEHOLDER if KEY_LINE.fullmatch(command) else filter_sensitive_content(command)


def filter_picture_text(text: str) -> str:
    """The same for text read from a picture"""
    return SENSITIVE_PLACEHOLDER if KEY_BEGINNINGS.search(text) else filter_sensitive_content(text)


class OCRAgent:
    """Handle OCR processing for images with privacy controls"""
    
    def __init__(self):
        """Initialize OCR agent"""
        self.tesseract_available = self._check_tesseract()
        if not self.tesseract_available:
            print("Warning: tesseract or its English text data is missing, so copied images are not saved: "
                  "without their text they cannot be checked for passwords. See the README for the packages.")
    
    def _check_tesseract(self) -> bool:
        """Check if Tesseract is installed and can read English; Arch installs it without"""
        try:
            result = subprocess.run(
                ['tesseract', '--list-langs'],
                capture_output=True,
                text=True,
                timeout=5
            )
            return result.returncode == 0 and 'eng' in (result.stdout + result.stderr).split()
        except (FileNotFoundError, subprocess.SubprocessError, OSError):
            return False

    def process_image(self, image_data: bytes) -> Optional[Dict[str, Any]]:
        """
        Extract text from image using OCR
        Args:
            image_data: The image file's content
        Returns:
            Dict with extracted text and metadata
        """
        if not self.tesseract_available:
            return {
                'success': False,
                'error': 'Tesseract not available',
                'timestamp': datetime.utcnow()
            }
        
        try:
            # Not through a file: a capture stopped meanwhile would leave the picture there, passwords and all
            result = subprocess.run(
                ['tesseract', 'stdin', 'stdout', '-l', 'eng', '--psm', '1'],  # 1: also turned pictures
                input=image_data,
                capture_output=True,
                timeout=120
            )
            
            if result.returncode == 0:
                extracted_text = result.stdout.decode('utf-8', errors='replace').strip()
                return {
                    'success': True,
                    'extracted_text': extracted_text,
                    'confidence': 0.85,  # Default confidence (tesseract doesn't provide this easily)
                    'timestamp': datetime.utcnow()
                }
            else:
                return {
                    'success': False,
                    'error': result.stderr.decode('utf-8', errors='replace'),
                    'timestamp': datetime.utcnow()
                }
        
        except subprocess.TimeoutExpired:
            return {
                'success': False,
                'error': 'OCR processing timeout',
                'timestamp': datetime.utcnow()
            }
        except Exception as e:
            return {
                'success': False,
                'error': str(e),
                'timestamp': datetime.utcnow()
            }
    
    def process_clipboard_image(self, image_data: Optional[bytes] = None) -> Optional[Dict[str, Any]]:
        """
        Process image from clipboard
        Args:
            image_data: Binary image data from clipboard
        Returns:
            Dict with extracted text and metadata
        """
        if image_data is None:
            # Try to get image from clipboard
            image_data = self._get_clipboard_image()
        
        if image_data is None:
            return {
                'success': False,
                'error': 'No image data provided or found in clipboard',
                'timestamp': datetime.utcnow()
            }
        
        image_data = self._as_png(image_data)
        result = self.process_image(image_data)
        if result and result.get('success'):
            filtered_text = filter_picture_text(result['extracted_text'])
            if filtered_text == result['extracted_text']:
                result['image_path'] = self._store_image(image_data)
            else:
                result['extracted_text'] = filtered_text
                result['image_path'] = None
        return result
    
    @staticmethod
    def _as_png(image_data: bytes) -> bytes:
        """The picture as PNG, which its file name and the dashboard promise"""
        if image_data.startswith(b'\x89PNG'):
            return image_data
        from PIL import Image, ImageOps
        try:
            with Image.open(io.BytesIO(image_data)) as image:
                upright = ImageOps.exif_transpose(image)  # Photos say in a note which side is up; PNG viewers ignore it
                png = io.BytesIO()
                (upright.convert('RGB') if upright.mode in ('CMYK', 'YCbCr') else upright).save(png, 'PNG')
                return png.getvalue()
        except Exception as e:
            print(f"   A copied picture could not be converted: {e}")
            return image_data

    @staticmethod
    def _store_image(image_data: bytes) -> str:
        """Save an image to permanent storage and return its path"""
        # Copied screenshots can hold anything: folder and files for this user only, from the first byte
        os.makedirs(IMAGE_DIR, mode=0o700, exist_ok=True)
        os.chmod(IMAGE_DIR, 0o700)
        image_path = os.path.join(IMAGE_DIR, f"{hashlib.sha256(image_data).hexdigest()}.png")
        # Until its event is saved, so a capture that stops before that leaves no image nobody can find
        open(image_path + UNSAVED, 'w').close()
        fd = os.open(image_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            with os.fdopen(fd, 'r+b') as image:
                os.fchmod(image.fileno(), 0o600)
                # Copied before: writing it again could break the picture of the earlier event
                if image.read() != image_data:
                    image.seek(0)
                    image.truncate()
                    image.write(image_data)
        except OSError as e:
            if e.errno in (errno.ENOSPC, errno.EDQUOT):
                os.truncate(image_path, 0)  # Half a picture would take the space smaller ones still fit in
            raise
        return image_path

    def _get_clipboard_image(self) -> Optional[bytes]:
        """Get image data from system clipboard"""
        try:
            # Try xclip (X11)
            result = subprocess.run(
                ['xclip', '-selection', 'clipboard', '-t', 'image/png', '-o'],
                capture_output=True,
                timeout=5
            )
            if result.returncode == 0 and result.stdout:
                return result.stdout
        except (FileNotFoundError, subprocess.SubprocessError, OSError):
            pass

        try:
            # Try wl-paste (Wayland)
            result = subprocess.run(
                ['wl-paste', '--type', 'image/png'],
                capture_output=True,
                timeout=5
            )
            if result.returncode == 0 and result.stdout:
                return result.stdout
        except (FileNotFoundError, subprocess.SubprocessError, OSError):
            pass
        
        return None


if __name__ == '__main__':
    # Test OCR agent
    ocr = OCRAgent()
    
    if ocr.tesseract_available:
        print("✅ Tesseract is available")
        
        # Try to process an image if one is provided
        import sys
        if len(sys.argv) > 1:
            with open(sys.argv[1], 'rb') as image:
                result = ocr.process_image(image.read()) or {}
            print("\nOCR Result:")
            print(f"  Success: {result.get('success')}")
            print(f"  Text: {result.get('extracted_text', '')[:200]}")
        else:
            print("\nTo test: python ocr_agent.py <image_path>")
    else:
        print("❌ Tesseract not available")
        print("Install with: sudo apt-get install tesseract-ocr")
