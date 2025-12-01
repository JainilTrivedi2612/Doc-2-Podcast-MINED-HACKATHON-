"""Create an original synthetic research fixture, without network access.

This is illustrative test material, not a real publication or empirical result.
"""

from pathlib import Path

import pymupdf


def main() -> None:
    pages = [
        "SYNTHETIC RESEARCH FIXTURE\n"
        "Comparing Two Illustrative Irrigation Schedules\n\n"
        "Abstract\n"
        "This fictional study compares fixed and sensor-based irrigation schedules. "
        "All data are synthetic. These observations are intended only to demonstrate "
        "document processing, and must not be treated as agricultural advice.\n\n"
        "1. Introduction\n"
        "Water availability motivates the comparison of irrigation strategies. "
        "A simulated example allows an explanation of methods, results and uncertainty "
        "without claiming any observations about real farms.\n\n"
        "2. Methods\n"
        "The authors simulated twelve plots for thirty days while holding soil assumptions "
        "constant. Six plots followed a fixed schedule; six followed a sensor-based schedule. "
        "The example did not include real sensor readings or field measurements.",
        "3. Results\n"
        "Under the selected simulation assumptions, the sensor-based group used eighteen "
        "percent less water. This is an invented illustrative result, not a measured effect. "
        "The example demonstrates how a podcast should qualify a numeric claim.\n\n"
        "4. Limitations\n"
        "The small synthetic dataset does not establish performance across climates, crops "
        "or soil types. No causal or operational recommendation follows from this example. "
        "A real study would require field measurements and uncertainty estimates.\n\n"
        "5. Conclusion\n"
        "The example illustrates a comparison of two simulated schedules and the need to "
        "communicate limitations alongside a reported result. It is a pipeline fixture only.\n\n"
        "6. References\n"
        "No external research publication is cited; this is original synthetic test material.",
    ]
    output = Path(__file__).with_name("sample-paper.pdf")
    with pymupdf.open() as document:
        for text in pages:
            page = document.new_page()
            remaining = page.insert_textbox(pymupdf.Rect(50, 50, 545, 785), text, fontsize=11)
            if remaining < 0:
                raise RuntimeError("Sample content overflowed the page.")
        document.set_metadata({"title": "Synthetic research fixture", "author": "Doc to Podcast"})
        document.save(output)
    print(output)


if __name__ == "__main__":
    main()
