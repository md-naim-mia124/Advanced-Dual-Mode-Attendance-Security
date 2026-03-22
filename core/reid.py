import cv2, numpy as np
def color_signature(frame, box):
    x1,y1,x2,y2 = map(int, box); x1,y1 = max(x1,0), max(y1,0)
    crop = frame[y1:y2, x1:x2]
    if crop.size == 0: return np.zeros(64, dtype="float32")
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv],[0,1],None,[8,8],[0,180,0,256]).flatten().astype("float32")
    hist /= (np.linalg.norm(hist)+1e-8); return hist
def iou(a,b):
    ax1,ay1,ax2,ay2=a; bx1,by1,bx2,by2=b
    ix1,iy1=max(ax1,bx1),max(ay1,by1); ix2,iy2=min(ax2,bx2),min(ay2,by2)
    inter=max(0,ix2-ix1)*max(0,iy2-iy1)
    ua=(ax2-ax1)*(ay2-ay1); ub=(bx2-bx1)*(by2-by1)
    union=ua+ub-inter+1e-8; return inter/union
