"""
Test script to verify bounding box extraction
"""
import cv2
import numpy as np
import sys
import os

# Add directories to path
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'image-worker'))
from shared import config

# Import ImageProcessor class directly
import cv2
import numpy as np

class ImageProcessor:
    """Image processing logic for bounding box extraction"""

    def __init__(self, bbox_width_min, bbox_width_max, bbox_height_min):
        self.bbox_width_min = bbox_width_min
        self.bbox_height_min = bbox_height_min

    def sort_contours(self, cnts, method="left-to-right"):
        """Sort contours by position"""
        reverse = False
        i = 0
        if method == "right-to-left" or method == "bottom-to-top":
            reverse = True
        if method == "top-to-bottom" or method == "bottom-to-top":
            i = 1
        boundingBoxes = [cv2.boundingRect(c) for c in cnts]
        (cnts, boundingBoxes) = zip(
            *sorted(zip(cnts, boundingBoxes), key=lambda b: b[1][i], reverse=reverse)
        )
        return (cnts, boundingBoxes)

    def sort_serialwise(self, boundingBoxes):
        """Sort bounding boxes by row and column (serial-wise)"""
        sorted_mapping = {}
        for i in range(len(boundingBoxes)):
            sorted_mapping[i] = (
                boundingBoxes[i][0],
                boundingBoxes[i][1] - boundingBoxes[i][1] % 10,
                boundingBoxes[i][2],
                boundingBoxes[i][3],
            )
        sorted_mapping = {
            k: v
            for k, v in sorted(sorted_mapping.items(), key=lambda x: (x[1][1], x[1][0]))
        }
        sorted_boundingBoxes = []
        for key, value in sorted_mapping.items():
            sorted_boundingBoxes.append(boundingBoxes[key])
        return sorted_boundingBoxes

    def extract_grid_structure(self, image: np.ndarray):
        """Extract grid structure and bounding boxes from image using morphological operations"""
        # Adaptive thresholding (optimized block size)
        img_bin = cv2.adaptiveThreshold(
            image, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
        )
        # Invert the image
        img_bin = 255 - img_bin

        # Defining a kernel length (optimized)
        kernel_length = np.array(image).shape[1] // 100

        # Vertical and horizontal kernels for line detection
        verticle_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, kernel_length))
        hori_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_length, 1))
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))

        # Morphological operations to detect lines (reduced iterations for speed)
        img_temp1 = cv2.erode(img_bin, verticle_kernel, iterations=2)
        verticle_lines_img = cv2.dilate(img_temp1, verticle_kernel, iterations=2)

        img_temp2 = cv2.erode(img_bin, hori_kernel, iterations=2)
        horizontal_lines_img = cv2.dilate(img_temp2, hori_kernel, iterations=2)

        # Combine vertical and horizontal lines
        img_final_bin = cv2.addWeighted(verticle_lines_img, 0.5, horizontal_lines_img, 0.5, 0.0)
        img_final_bin = cv2.erode(~img_final_bin, kernel, iterations=2)
        _, img_final_bin = cv2.threshold(
            img_final_bin, 128, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU
        )

        # Find contours - use RETR_LIST to get all boxes at the same level
        contours, _ = cv2.findContours(
            img_final_bin, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE
        )

        # Get bounding boxes for all contours
        all_bboxes = [cv2.boundingRect(c) for c in contours]

        # Filter by size - keep only voter entry boxes (full width boxes, not sub-boxes)
        # Voter entry boxes should be wider (includes both text and photo sections)
        filtered_bboxes = []
        for box in all_bboxes:
            x, y, w, h = box
            # Full voter entry boxes are around 800-900px wide and have minimum height
            if 750 <= w <= 1100 and h >= self.bbox_height_min:
                filtered_bboxes.append(box)

        # Sort by position (top to bottom, left to right)
        filtered_bboxes = sorted(filtered_bboxes, key=lambda b: (b[1] // 10, b[0]))

        # Remove duplicates by checking overlap
        final_bboxes = []
        for box in filtered_bboxes:
            x, y, w, h = box
            # Check if this box overlaps significantly with any existing box
            is_duplicate = False
            for existing in final_bboxes:
                ex, ey, ew, eh = existing
                # Calculate overlap
                overlap_x = max(0, min(x + w, ex + ew) - max(x, ex))
                overlap_y = max(0, min(y + h, ey + eh) - max(y, ey))
                overlap_area = overlap_x * overlap_y
                this_area = w * h
                # If more than 50% overlap, it's a duplicate
                if overlap_area > 0.5 * this_area:
                    is_duplicate = True
                    break
            if not is_duplicate:
                final_bboxes.append(box)

        return final_bboxes, img_final_bin

def test_bbox_extraction(image_path):
    """Test bounding box extraction on a sample image"""
    print(f"Testing bbox extraction on: {image_path}")

    # Load image
    image = cv2.imread(image_path, cv2.IMREAD_GRAYSCALE)
    if image is None:
        print(f"Failed to load image: {image_path}")
        return

    print(f"Image size: {image.shape}")

    # Initialize processor
    processor = ImageProcessor(
        bbox_width_min=config.BBOX_WIDTH_MIN,
        bbox_width_max=config.BBOX_WIDTH_MAX,
        bbox_height_min=config.BBOX_HEIGHT_MIN
    )

    # Extract bounding boxes
    print("Extracting bounding boxes...")
    bboxes, grid_img = processor.extract_grid_structure(image)

    print(f"Found {len(bboxes)} bounding boxes")
    print(f"Expected: ~30 boxes")

    # Draw bounding boxes on image for visualization
    output_img = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR)
    for idx, (x, y, w, h) in enumerate(bboxes):
        cv2.rectangle(output_img, (x, y), (x+w, y+h), (0, 255, 0), 2)
        cv2.putText(output_img, str(idx), (x+5, y+20),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 0, 0), 2)
        print(f"  Box {idx}: x={x}, y={y}, w={w}, h={h}")

    # Save output
    output_path = "test_bbox_output.jpg"
    cv2.imwrite(output_path, output_img)
    print(f"Saved visualization to: {output_path}")

    # Save grid detection
    grid_path = "test_grid_output.jpg"
    cv2.imwrite(grid_path, grid_img)
    print(f"Saved grid detection to: {grid_path}")

    return len(bboxes)

if __name__ == "__main__":
    test_image = "sample_voter_page.jpg"
    if not os.path.exists(test_image):
        print(f"Sample image not found: {test_image}")
        print("Please ensure the sample image is in the current directory")
        sys.exit(1)

    bbox_count = test_bbox_extraction(test_image)

    if bbox_count == 30:
        print("\n✓ SUCCESS: Found exactly 30 bounding boxes!")
    elif 28 <= bbox_count <= 32:
        print(f"\n⚠ WARNING: Found {bbox_count} boxes (expected 30)")
    else:
        print(f"\n✗ FAILED: Found {bbox_count} boxes (expected 30)")
