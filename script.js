const validateContent = () => {
    const content = document.getElementById("blogContent").value.length;
    const terms = document.getElementById("termsCheckbox");

    if (content <= 25) {
        alert("Blog content should be more than 25 characters");
        return false;
    }

    if (!terms.checked){
        alert("You must agree to the terms and conditions");
        return false;
    }
    return true;
};

const blogCounter = (() => {
    let count = 0;
    return () => ++count;
})();


document.getElementById("blogForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!validateContent()) return;

    const title = document.getElementById("blogTitle").value;
    const name = document.getElementById("name").value;
    const email = document.getElementById("email").value;
    const content = document.getElementById("blogContent").value; 

    const formData = { title, name, email, content, timestamp: new Date().toISOString() };

    const jsonBlogdata = JSON.stringify(formData);
    console.log("Blog Content (String):", jsonBlogdata);


    const parsedBlogdata = JSON.parse(jsonBlogdata);
    console.log("Blog Content (JSON):", parsedBlogdata);


    console.log("Blog Title:", title);
    console.log("Email:", email);


    const currentCount = blogCounter();
    const updatedContent = { ...parsedBlogdata, submissionDate: new Date() };
    console.log("Blog Counter:", currentCount);
    console.log("Updated Blog:", updatedContent);

});