const swapButton = document.querySelector("#swap-stations");
const originSelect = document.querySelector("#origin");
const destinationSelect = document.querySelector("#destination");

if (swapButton && originSelect && destinationSelect) {
    swapButton.addEventListener("click", () => {
        const oldOrigin = originSelect.value;
        originSelect.value = destinationSelect.value;
        destinationSelect.value = oldOrigin;
    });
}
