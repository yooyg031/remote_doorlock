"""관리자 비밀번호 해시 생성:  python -m server.passwd
출력된 값을 .env의 RDL_ADMIN_PASS_HASH에 넣는다. 비밀번호 원문은 어디에도 저장하지 않는다."""
import getpass
import secrets

from .auth import hash_password

if __name__ == "__main__":
    pw = getpass.getpass("새 관리자 비밀번호: ")
    if len(pw) < 8:
        raise SystemExit("8자 이상으로 정하세요.")
    if pw != getpass.getpass("한 번 더: "):
        raise SystemExit("두 입력이 다릅니다.")
    print("RDL_ADMIN_PASS_HASH=" + hash_password(pw))
    print("RDL_SECRET_KEY=" + secrets.token_hex(32) + "   # 처음 설치할 때만 새로 만든다")
