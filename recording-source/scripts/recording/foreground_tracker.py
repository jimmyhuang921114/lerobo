"""Acquire a foreground object near the reading zone center and track its features."""
import cv2
import numpy as np


class ForegroundTracker:
    def __init__(self):
        self.background = None
        self.samples = []
        self.collecting = False
        self.reset_target()
        self.status = "請先清空讀字區，然後建立背景"

    def reset_target(self):
        self.points = None
        self.previous = None
        self.box = None
        self.lost = False

    def capture_background(self):
        self.__init__()
        self.collecting = True

    def update(self, image, size, threshold):
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        h, w = gray.shape
        rw, rh = (max(1, round(a*b/100)) for a, b in zip((w,h),size))
        x, y = (w-rw)//2, (h-rh)//2
        zone = (x, y, rw, rh)
        mask = np.zeros_like(gray)
        if self.collecting:
            self.samples.append(blurred)
            self.status = f"建立背景 {len(self.samples)}/15"
            if len(self.samples) == 15:
                self.background = np.median(self.samples, axis=0).astype(np.uint8)
                self.samples.clear()
                self.collecting = False
                self.status = "背景就緒，請把目標移入中央框"
            return mask, zone
        if self.background is None:
            return mask, zone
        _, mask = cv2.threshold(cv2.absdiff(blurred,self.background),threshold,255,cv2.THRESH_BINARY)
        kernel = np.ones((3,3),np.uint8)
        mask = cv2.morphologyEx(mask,cv2.MORPH_OPEN,kernel)
        mask = cv2.morphologyEx(mask,cv2.MORPH_CLOSE,kernel)
        if self.points is not None:
            self.track(gray)
        elif not self.lost:
            zone_mask = np.zeros_like(mask)
            zone_mask[y:y+rh,x:x+rw] = mask[y:y+rh,x:x+rw]
            contours,_ = cv2.findContours(zone_mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
            candidates = [c for c in contours if cv2.contourArea(c) >= max(64,rw*rh*.015)]
            if candidates:
                def distance(c):
                    bx,by,bw,bh=cv2.boundingRect(c)
                    return (bx+bw/2-w/2)**2+(by+bh/2-h/2)**2
                contour=min(candidates,key=distance)
                interior=np.zeros_like(mask)
                cv2.drawContours(interior,[contour],-1,255,-1)
                interior=cv2.erode(interior,kernel,iterations=2)
                points=cv2.goodFeaturesToTrack(gray,60,.02,4,mask=interior)
                if points is not None and len(points)>=6:
                    self.points=points
                    self.box=cv2.boundingRect(contour)
                    self.status="已鎖定前景，追蹤框內對焦"
        self.previous=gray
        return mask,zone

    def track(self, gray):
        dst,valid,_=cv2.calcOpticalFlowPyrLK(self.previous,gray,self.points,None)
        if dst is not None:
            src=self.points[valid.ravel()==1]
            dst=dst[valid.ravel()==1]
            if len(src)>=5:
                transform,inliers=cv2.estimateAffinePartial2D(src,dst,method=cv2.RANSAC,ransacReprojThreshold=2)
                if transform is not None and inliers.sum()>=max(5,len(src)*.6):
                    x,y,w,h=self.box
                    center=transform @ np.array([x+w/2,y+h/2,1])
                    scale=np.linalg.norm(transform[:,0])
                    nw,nh=round(w*scale),round(h*scale)
                    nx,ny=round(center[0]-nw/2),round(center[1]-nh/2)
                    if (.8<=scale<=1.25 and min(nw,nh)>=8 and nx>=0 and ny>=0
                            and nx+nw<=gray.shape[1] and ny+nh<=gray.shape[0]):
                        self.box=(nx,ny,nw,nh)
                        self.points=dst[inliers.ravel()==1].reshape(-1,1,2)
                        return
        self.reset_target()
        self.lost=True
        self.status="追蹤中斷，焦點已保持；將目標放回中央後按重新鎖定"
