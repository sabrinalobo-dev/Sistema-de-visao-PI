import cv2

print("=== INICIANDO DIAGNÓSTICO DE CÂMARAS ===")

for idx in range(4):
    print(f"\n[A testar Índice {idx}]...")
    
    # 1. Tenta com backend genérico do Windows
    cap = cv2.VideoCapture(idx)
    
    if cap.isOpened():
        ret, frame = cap.read()
        if ret and frame is not None:
            print(f"  -> SUCESSO! Câmara aberta no ÍNDICE {idx} (Backend Padrão)")
            print(f"     Resolução detectada: {frame.shape[1]}x{frame.shape[0]}")
        else:
            print(f"  -> AVISO: ÍNDICE {idx} abriu, mas o frame veio VAZIO.")
        cap.release()
    else:
        print(f"  -> Falha com backend padrão no ÍNDICE {idx}.")

    # 2. Tenta com backend DirectShow (CAP_DSHOW)
    cap_dshow = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
    if cap_dshow.isOpened():
        ret, frame = cap_dshow.read()
        if ret and frame is not None:
            print(f"  -> SUCESSO! Câmara aberta no ÍNDICE {idx} (Backend DirectShow)")
        cap_dshow.release()

print("\n=== FIM DO DIAGNÓSTICO ===")